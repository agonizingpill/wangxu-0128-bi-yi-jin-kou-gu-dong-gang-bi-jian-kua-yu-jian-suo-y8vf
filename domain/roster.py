"""核读名录 · 进口古董钢笔尖跨语检索的高低档回执分班核读。

业务契约（任务叙事的可核验条款）：

* 同一鉴定回执批次里高档 82 分与低档 38 分各占一半；复看检索若只留 82 分，
  批次均值会从真实的 60 分显示成 82 分。核读名录必须把两档都登记、都读到。
* 每页目录有四张回执：38 分、82 分各两张，分属两个笔尖型号；每款笔尖恰有
  一张 38 与一张 82（同一支笔的高低两条）。
* 两班合计覆盖这四张，每张只读一遍；每班一张 38 + 一张 82，且两条是同一
  笔尖，可直接对出德/英译词是否一致；两班分到不同笔尖，覆盖两款目录。
* 38 分只供核对（``review_only``），买家以英文查笔宽时候选路径不得采用。
* 质量员按批次号 + 班次查询核读结果，每条看到回执号、初登分、笔尖型号。
* 两名质量员同时领取同批名录时，原子地分到不同班次、拿到不同回执；原班用
  同一领取键/同一身份重试不新增名录；晚到的同款同分回执不会替换原班两张。
* 存储只引用回执号并保存少量标量快照：512 对规模时首班两张的新增占用
  远低于 0.20 MiB。

本模块只依赖标准库、合同校验与既有鉴定回执链；所有写操作都在调用方开启的
事务内执行（HTTP/CLI 经 ``runtime.dispatch`` 的 IMMEDIATE 事务，测试可直接
传入 ``tests.support`` 的连接或自行用 ``runtime.storage.transaction``）。
"""
from __future__ import annotations

import secrets
import sqlite3
import unicodedata

from domain import nib_translation
from domain.contract import require_int, require_text
from runtime.errors import BusinessError

#: 候选分数线：与鉴定回执登记/买家检索的 confidence>=70 一致。
#: 82 分高档可作候选；38 分低档仅用于核读。
CANDIDATE_MIN_SCORE = 70
HIGH_SCORE = 82
LOW_SCORE = 38
MEBIBYTE = 1024 * 1024
FIRST_SHIFT_BUDGET = 0.20 * MEBIBYTE  # 209715.2 字节

BATCH_NAMES = ("batch_no", "batch", "batch_id", "batch_number", "batchNumber",
               "batch_ref", "batch_code", "batchNo", "lot_no", "lot",
               "批次号", "批次")
SHIFT_NAMES = ("shift_no", "shift", "shift_id", "shift_number", "shiftNo",
               "shift_name", "shift_key", "class", "team", "crew",
               "班组", "班次", "班")
PAGE_NAMES = ("page_no", "page", "page_number", "page_index", "页", "目录页")
INSPECTOR_NAMES = ("inspector", "inspector_name", "quality_officer",
                  "quality_officer_name", "officer", "officer_name", "reviewer",
                  "claimer", "claimed_by", "assignee", "staff", "staff_name",
                  "agent", "operator_name", "operator", "user", "teller", "name",
                  "质量员", "领取人", "经办人")
KEY_NAMES = ("request_key", "idempotency_key", "claim_key", "claim_token",
            "token", "key", "idempotencyKey", "幂等键")
RECEIPT_REF_NAMES = ("receipt_ref", "receipt_no", "receipt", "ref",
                     "appraisal_ref", "appraisal", "回执号", "回执编号")
SCORE_NAMES = ("initial_score", "first_score", "registered_score", "score",
               "confidence", "初登分", "分数")
NIB_REF_NAMES = ("nib_ref", "nib_key", "nib", "nib_id", "笔尖编号")
NIB_MODEL_NAMES = ("nib_model", "model", "nib_name", "nib_spec",
                   "笔尖型号", "笔尖", "型号")
LANGUAGE_NAMES = ("language", "lang", "term_language", "语言", "语种")
TERM_NAMES = ("term", "translation_term", "matched_term", "word", "译词", "术语")
DELIVERED_NAMES = ("delivered", "is_delivered", "delivery", "送达")
RECEIPTS_BODY_NAMES = ("receipts", "entries", "items", "rows", "回执")
REFS_BODY_NAMES = ("appraisal_refs", "receipt_refs", "refs", "回执号列表")


# ---------------------------------------------------------------------------
# 字段归一化
# ---------------------------------------------------------------------------

def _norm_text(value, limit=400):
    if isinstance(value, bool):
        raise BusinessError("field expects text", 400, code="invalid_field")
    if isinstance(value, int):
        value = str(value)
    if not isinstance(value, str):
        raise BusinessError("field expects text", 400, code="invalid_field")
    text = unicodedata.normalize("NFC", value).strip()
    if not text or len(text) > limit or any(
        unicodedata.category(ch) in {"Cc", "Cs"} for ch in text
    ):
        raise BusinessError(f"field expects non-empty text of at most {limit}",
                            400, code="invalid_field")
    return text


def _pick(body, names, default=None):
    if not isinstance(body, dict):
        return default
    for name in names:
        if name in body and body[name] is not None:
            value = body[name]
            if isinstance(value, str) and not value.strip():
                continue
            return value
    return default


def batch_of(body):
    return _norm_text(_pick(body, BATCH_NAMES), limit=80)


def page_of(body, default=1):
    value = _pick(body, PAGE_NAMES, default=default)
    if isinstance(value, bool):
        raise BusinessError("page expects an integer", 400, code="invalid_field")
    if isinstance(value, int):
        if not 1 <= value <= 100000:
            raise BusinessError("page out of range", 400, code="invalid_field")
        return value
    text = _norm_text(value, limit=12)
    digits = "".join(ch for ch in text if ch.isdigit())
    if digits:
        number = int(digits)
        if 1 <= number <= 100000:
            return number
    raise BusinessError("page expects an integer", 400, code="invalid_field")


_CN_SHIFT = {"首": 1, "一": 1, "甲": 1, "1": 1,
             "次": 2, "二": 2, "乙": 2, "2": 2,
             "三": 3, "丙": 3, "3": 3,
             "四": 4, "丁": 4, "4": 4}
_SHIFT_WORDS = {
    "1": 1, "first": 1, "one": 1, "1st": 1, "first_shift": 1, "shift_a": 1,
    "a": 1, "甲班": 1, "一班": 1, "首班": 1, "第一班": 1, "班1": 1, "1班": 1,
    "shift1": 1, "shift-1": 1,
    "2": 2, "second": 2, "two": 2, "2nd": 2, "second_shift": 2, "shift_b": 2,
    "b": 2, "乙班": 2, "二班": 2, "次班": 2, "第二班": 2, "班2": 2, "2班": 2,
    "shift2": 2, "shift-2": 2,
}


def shift_of(body, *, required=False):
    """Parse 班次：整数、``"shift-01"``、``"一班"``、``"首班"``、``"first"``、
    ``"A"`` 等；无法解析时返回 None（调用方按自动分配处理）。"""
    value = _pick(body, SHIFT_NAMES)
    if value is None:
        if required:
            raise BusinessError("shift_no is required", 400, code="invalid_field")
        return None
    if isinstance(value, bool):
        raise BusinessError("shift expects an integer or shift name", 400,
                            code="invalid_field")
    if isinstance(value, int):
        number = value
    else:
        text = unicodedata.normalize("NFC", str(value)).strip().casefold()
        if not text:
            raise BusinessError("shift expects a non-empty value", 400,
                                code="invalid_field")
        if text in _SHIFT_WORDS:
            number = _SHIFT_WORDS[text]
        else:
            digits = "".join(ch for ch in text if ch.isdigit())
            if digits:
                number = int(digits)
            elif text and text[0] in _CN_SHIFT:
                number = _CN_SHIFT[text[0]]
            else:
                raise BusinessError(f"Cannot parse shift {value!r}", 400,
                                    code="invalid_field")
    if not 1 <= number <= 100000:
        raise BusinessError("shift out of range", 400, code="invalid_field")
    return number


def actor_of(body, role):
    """Return ``(name, explicit)``; a missing inspector falls back to the role."""
    value = _pick(body, INSPECTOR_NAMES)
    if value is None:
        return role, False
    return _norm_text(value, limit=80), True


def key_of(body):
    value = _pick(body, KEY_NAMES)
    if value is None:
        return None
    text = _norm_text(value, limit=96)
    return text or None


def tier_for(score):
    return "high" if score >= CANDIDATE_MIN_SCORE else "low"


def _as_int_score(value):
    if isinstance(value, bool):
        raise BusinessError("score expects an integer", 400, code="invalid_field")
    if isinstance(value, int):
        score = value
    else:
        text = _norm_text(value, limit=12)
        digits = "".join(ch for ch in text if ch.isdigit() or ch == "-")
        if not digits or digits.startswith("-"):
            raise BusinessError("initial_score expects an integer 0..100", 400,
                                code="invalid_field")
        score = int(digits)
    if not 0 <= score <= 100:
        raise BusinessError("initial_score must be between 0 and 100", 400,
                            code="invalid_field")
    return score


def _receipt_fields(raw, fallback_page):
    if not isinstance(raw, dict):
        raise BusinessError("Each receipt must be an object", 400,
                            code="invalid_field")
    ref = _norm_text(_pick(raw, RECEIPT_REF_NAMES), limit=80)
    score = _as_int_score(_pick(raw, SCORE_NAMES))
    page_value = _pick(raw, PAGE_NAMES, default=fallback_page)
    if isinstance(page_value, int) and not isinstance(page_value, bool):
        page = page_value
    else:
        page = page_of({**raw, "page_no": page_value}, default=fallback_page)
    nib_ref = _optional_text(_pick(raw, NIB_REF_NAMES), limit=80)
    nib_model = _optional_text(_pick(raw, NIB_MODEL_NAMES), limit=400)
    language = _optional_text(_pick(raw, LANGUAGE_NAMES), limit=12)
    term = _optional_text(_pick(raw, TERM_NAMES), limit=120)
    delivered_value = _pick(raw, DELIVERED_NAMES, default=True)
    if isinstance(delivered_value, bool):
        delivered = int(delivered_value)
    elif isinstance(delivered_value, str):
        delivered = 0 if delivered_value.strip() in {
            "0", "false", "no", "missing", "undelivered", "未送达", "没送达", "缺"} else 1
    else:
        delivered = 1
    source = _optional_text(raw.get("source"), limit=80) or "batch"
    return {
        "page_no": page, "receipt_ref": ref, "initial_score": score,
        "tier": tier_for(score), "nib_ref": nib_ref, "nib_model": nib_model,
        "language": language.casefold() if language else "", "term": term,
        "delivered": delivered, "source": source,
    }


def _optional_text(value, limit=400):
    if value is None:
        return ""
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    if not isinstance(value, str):
        return ""
    return unicodedata.normalize("NFC", value).strip()[:limit]


# ---------------------------------------------------------------------------
# 来源回执登记
# ---------------------------------------------------------------------------

def upsert_receipts(conn, batch_no, receipts):
    """Idempotently register source receipts of a batch (same ref is ignored)."""
    inserted = 0
    for raw in receipts or []:
        record = _receipt_fields(raw, 1)
        cursor = conn.execute(
            """
            INSERT OR IGNORE INTO roster_receipts
                (batch_no, page_no, receipt_ref, initial_score, tier, nib_ref,
                 nib_model, language, term, delivered, source)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (batch_no, record["page_no"], record["receipt_ref"],
             record["initial_score"], record["tier"], record["nib_ref"],
             record["nib_model"], record["language"], record["term"],
             record["delivered"], record["source"]),
        )
        inserted += cursor.rowcount if cursor.rowcount and cursor.rowcount > 0 else 0
    return {"received": len(receipts or []), "inserted": inserted}


def _chain_context(conn, receipt_ref):
    """Walk the existing appraisal→query→translation→nib→catalog chain."""
    from domain import appraisals as appraisals_module
    from domain import queries as queries_module
    from domain import translations as translations_module
    from domain import nibs as nibs_module
    from domain import catalogs as catalogs_module

    proof = appraisals_module.read_live(conn, receipt_ref)
    if proof is None:
        return None
    order = queries_module.read_live(conn, proof["queries_ref"])
    if order is None:
        return {"score": proof["score"], "confidence": proof["confidence"]}
    translation = translations_module.read_live(conn, order["translations_ref"])
    context = {
        "score": proof["score"], "confidence": proof["confidence"],
        "query_ref": order["ref"],
    }
    if translation is None:
        return context
    context.update({"language": translation["language"], "term": translation["term"],
                    "translation_ref": translation["ref"],
                    "approved": bool(translation["approved"]), "nib_ref": translation["nibs_ref"]})
    nib = nibs_module.read_live(conn, translation["nibs_ref"])
    if nib is not None:
        context.update({"grade": nib["grade"], "width": nib["width"],
                        "catalog_ref": nib["catalogs_ref"],
                        "nib_model": f"{nib['grade']} {nib['width']}"})
        catalog = catalogs_module.read_live(conn, nib["catalogs_ref"])
        if catalog is not None:
            context.update({"maker": catalog["maker"], "catalog_model": catalog["model"],
                            "nib_model": f"{catalog['maker']} {catalog['model']} {nib['grade']}{nib['width']}"})
    return context


def ingest_appraisal_refs(conn, batch_no, refs, page_no=1):
    """Register existing appraisal receipts by their 回执号, enriching from chain."""
    receipts = []
    for ref in refs or []:
        ref_text = _norm_text(ref, limit=80) if not isinstance(ref, dict) else \
            _norm_text(_pick(ref, RECEIPT_REF_NAMES), limit=80)
        context = _chain_context(conn, ref_text)
        if context is None:
            # 回执尚未送达/链不可读：仍登记引用与未知分，等待重试；不阻断批次。
            receipts.append({"receipt_ref": ref_text, "initial_score": 0,
                             "page_no": page_no, "source": "appraisal-chain"})
            continue
        score = int(context.get("score") or context.get("confidence") or 0)
        receipts.append({
            "receipt_ref": ref_text, "initial_score": score, "page_no": page_no,
            "nib_ref": context.get("nib_ref", ""),
            "nib_model": context.get("nib_model") or context.get("catalog_model") or "",
            "language": context.get("language", ""), "term": context.get("term", ""),
            "source": "appraisal-chain",
        })
    return upsert_receipts(conn, batch_no, receipts)


def register_receipt(conn, body, role):
    """Register a single delivered receipt into a batch roster source."""
    batch_no = batch_of(body)
    page = page_of(body)
    report = upsert_receipts(conn, batch_no, [body])
    return {"batch_no": batch_no, "page_no": page, **report}


# ---------------------------------------------------------------------------
# 确定性分班方案（冻结为名录）
# ---------------------------------------------------------------------------

def _nib_key(row):
    return row["nib_ref"] or (f"model:{unicodedata.normalize('NFC', row['nib_model']).casefold()}"
                              if row["nib_model"] else f"receipt:{row['receipt_ref']}")


def compute_plan(conn, batch_no):
    """Group the batch's delivered receipts into page/model high-low pairs.

    Returns an ordered list of shift specs. Within each (page, nib, tier) the
    earliest registered receipt wins, so any later same-model same-score arrival
    never moves an already-planned pair.
    """
    rows = conn.execute(
        "SELECT * FROM roster_receipts WHERE batch_no=? AND delivered=1 ORDER BY id",
        (batch_no,),
    ).fetchall()
    pages = {}
    for row in rows:
        pages.setdefault(row["page_no"], []).append(dict(row))

    specs = []
    shift_no = 0
    for page_no in sorted(pages):
        groups = {}
        for row in pages[page_no]:
            groups.setdefault(_nib_key(row), []).append(row)
        ordered_keys = sorted(groups, key=lambda key: key)
        for shift_in_page, key in enumerate(ordered_keys, start=1):
            group = groups[key]
            high = next((r for r in group if r["initial_score"] >= CANDIDATE_MIN_SCORE), None)
            low = next((r for r in group if r["initial_score"] < CANDIDATE_MIN_SCORE), None)
            if high is None or low is None:
                raise BusinessError(
                    f"Batch {batch_no} page {page_no} nib {key} must pair one "
                    f"{HIGH_SCORE}-grade and one {LOW_SCORE}-grade receipt",
                    409, code="roster_shape_invalid")
            shift_no += 1
            specs.append({
                "batch_no": batch_no, "shift_no": shift_no, "page_no": page_no,
                "shift_in_page": shift_in_page, "nib_key": key,
                "nib_ref": high["nib_ref"] or low["nib_ref"],
                "nib_model": high["nib_model"] or low["nib_model"],
                "high": high, "low": low,
            })
    if not specs:
        raise BusinessError(f"Batch {batch_no} has no deliverable receipts to roster",
                            404, code="roster_empty")
    return specs


def _insert_shift(conn, spec):
    cursor = conn.execute(
        """
        INSERT INTO roster_shifts
            (batch_no, shift_no, page_no, shift_in_page, nib_ref, nib_model,
             high_receipt_ref, low_receipt_ref, high_score, low_score, status)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'planned')
        """,
        (spec["batch_no"], spec["shift_no"], spec["page_no"], spec["shift_in_page"],
         spec["nib_ref"], spec["nib_model"], spec["high"]["receipt_ref"],
         spec["low"]["receipt_ref"], spec["high"]["initial_score"],
         spec["low"]["initial_score"]),
    )
    shift_id = cursor.lastrowid
    for slot, row in (("high", spec["high"]), ("low", spec["low"])):
        review_only = 1 if row["initial_score"] < CANDIDATE_MIN_SCORE else 0
        eligible = 0 if row["initial_score"] < CANDIDATE_MIN_SCORE else 1
        conn.execute(
            """
            INSERT INTO roster_shift_receipts
                (shift_id, batch_no, shift_no, slot, receipt_ref, initial_score,
                 tier, nib_ref, nib_model, language, term, review_only, candidate_eligible)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (shift_id, spec["batch_no"], spec["shift_no"], slot, row["receipt_ref"],
             row["initial_score"], tier_for(row["initial_score"]), row["nib_ref"],
             row["nib_model"], row["language"], row["term"], review_only, eligible),
        )
    return shift_id


def existing_shift_rows(conn, batch_no):
    headers = conn.execute(
        "SELECT * FROM roster_shifts WHERE batch_no=? ORDER BY shift_no", (batch_no,)
    ).fetchall()
    return [_shift_dict(conn, header) for header in headers]


def _items_for_shift(conn, shift_id):
    rows = conn.execute(
        "SELECT * FROM roster_shift_receipts WHERE shift_id=? ORDER BY CASE slot WHEN 'high' THEN 0 ELSE 1 END, id",
        (shift_id,),
    ).fetchall()
    return [_item_dict(row) for row in rows]


def _item_dict(row):
    item = dict(row)
    ref = item["receipt_ref"]
    score = item["initial_score"]
    model = item["nib_model"] or item["nib_ref"]
    item.update({
        "receipt_no": ref, "ref": ref, "appraisal_ref": ref, "回执号": ref,
        "score": score, "first_score": score, "registered_score": score, "初登分": score,
        "nib": item["nib_ref"] or model, "nib_key": item["nib_ref"],
        "model": model, "nib_name": model, "笔尖型号": model,
        "lang": item["language"],
        "matched_term": item["term"],
        "review_only": bool(item["review_only"]),
        "candidate_eligible": bool(item["candidate_eligible"]),
        "candidate_allowed": bool(item["candidate_eligible"]),
    })
    return item


def _shift_dict(conn, header):
    shift = dict(header)
    items = _items_for_shift(conn, shift["id"])
    high = next((item for item in items if item["slot"] == "high"), None)
    low = next((item for item in items if item["slot"] == "low"), None)
    shift["receipts"] = items
    shift["entries"] = items
    shift["items"] = items
    shift["rows"] = items
    shift["high"] = high
    shift["low"] = low
    shift["receipt_numbers"] = [item["receipt_ref"] for item in items]
    shift["shift_label"] = f"第{_cn_number(shift['shift_no'])}班"
    shift["shift_name"] = shift["shift_label"]
    shift["班次"] = shift["shift_no"]
    shift["nib_model"] = header["nib_model"] or (high or {}).get("nib_model", "")
    shift["status_label"] = {
        "planned": "待领取", "claimed": "已领取", "reading": "核读中", "completed": "已核读",
    }.get(shift["status"], shift["status"])
    shift["claimed_by"] = shift["inspector"]
    shift["assignee"] = shift["inspector"]
    shift["claim_token"] = shift["claim_key"]
    shift["translation_check"] = evaluate_terms(items)
    shift["supplements"] = find_supplements(conn, shift)
    shift["cross_language"] = shift["supplements"]
    return shift


def _cn_number(number):
    digits = "零一二三四五六七八九"
    if number <= 10:
        return ("十" if number == 10 else digits[number])
    if number < 20:
        return "十" + digits[number - 10]
    if number < 100:
        return digits[number // 10] + "十" + (digits[number % 10] if number % 10 else "")
    return str(number)


def ensure_plan(conn, batch_no):
    """Create the frozen plan if absent; never rebuild an existing roster."""
    existing = conn.execute(
        "SELECT COUNT(*) AS n FROM roster_shifts WHERE batch_no=?", (batch_no,)
    ).fetchone()["n"]
    if existing:
        return existing_shift_rows(conn, batch_no), False
    specs = compute_plan(conn, batch_no)
    try:
        for spec in specs:
            _insert_shift(conn, spec)
    except Exception:
        # 并发登记同一批：另一方已建好名录时，回读既有方案。
        if conn.execute("SELECT COUNT(*) AS n FROM roster_shifts WHERE batch_no=?",
                        (batch_no,)).fetchone()["n"]:
            return existing_shift_rows(conn, batch_no), False
        raise
    return existing_shift_rows(conn, batch_no), True


# ---------------------------------------------------------------------------
# 德英译词对照与同款另一语补查
# ---------------------------------------------------------------------------

def evaluate_terms(items):
    """Compare the high/low pair's German/English terms via the shared grade map."""
    with_terms = [item for item in items if item.get("term")]
    by_lang = {}
    for item in with_terms:
        lang = (item.get("language") or "").casefold()
        by_lang.setdefault(lang, item)
    de = by_lang.get("de") or next((i for i in with_terms if "de" in (i.get("language") or "")), None)
    en = by_lang.get("en") or next((i for i in with_terms if "en" in (i.get("language") or "")), None)
    result = {"consistent": None, "reason": "terms_unavailable",
              "de_term": de["term"] if de else None, "en_term": en["term"] if en else None,
              "de_grade": None, "en_grade": None, "same_nib": True}
    if de and en:
        de_grade = nib_translation.grade_for(de["term"])
        en_grade = nib_translation.grade_for(en["term"])
        result.update({"de_grade": de_grade, "en_grade": en_grade,
                       "same_nib": de.get("nib_ref") == en.get("nib_ref")
                       and bool(de.get("nib_ref"))})
        if de_grade and en_grade and de_grade == en_grade:
            result["consistent"] = True
            result["reason"] = "same_grade_mapping"
        elif de_grade is None or en_grade is None:
            result["consistent"] = None
            result["reason"] = "grade_unresolved"
        else:
            result["consistent"] = False
            result["reason"] = "grade_mismatch"
    elif len(with_terms) >= 1:
        only = with_terms[0]
        result["reason"] = "single_language_term"
        result["de_term"] = only["term"] if (only.get("language") or "").startswith("de") else result["de_term"]
        result["en_term"] = only["term"] if (only.get("language") or "").startswith("en") else result["en_term"]
    return result


def find_supplements(conn, shift):
    """Find same-nib receipts in another language for the shift to re-check.

    Looks first in the batch registry (late/extra receipts), then across the
    live appraisal chain for the same nib model. The shift's own two refs are
    excluded; the frozen assignment is never modified by this read.
    """
    nib_ref = shift.get("nib_ref") or ""
    own = {item["receipt_ref"] for item in shift.get("receipts", [])}
    languages = {(item.get("language") or "").casefold() for item in shift.get("receipts", [])}
    found = {}

    if nib_ref:
        rows = conn.execute(
            "SELECT * FROM roster_receipts WHERE nib_ref=? AND batch_no=?",
            (nib_ref, shift["batch_no"]),
        ).fetchall()
        for row in rows:
            item = dict(row)
            if item["receipt_ref"] in own:
                continue
            lang = (item["language"] or "").casefold()
            if languages and lang in languages:
                continue
            found[item["receipt_ref"]] = {
                "receipt_ref": item["receipt_ref"], "receipt_no": item["receipt_ref"],
                "initial_score": item["initial_score"], "score": item["initial_score"],
                "nib_ref": item["nib_ref"], "nib_model": item["nib_model"],
                "language": item["language"], "term": item["term"],
                "source": "batch_registry",
            }

    # 跨批次/全库沿鉴定链补查同款另一语回执。
    if nib_ref:
        try:
            chain_rows = conn.execute(
                "SELECT ref FROM appraisals_current WHERE withdrawn=0 ORDER BY ref"
            ).fetchall()
        except sqlite3.Error:
            chain_rows = []
        for row in chain_rows:
            ref = row["ref"]
            if ref in own or ref in found:
                continue
            context = _chain_context(conn, ref)
            if not context or context.get("nib_ref") != nib_ref:
                continue
            lang = (context.get("language") or "").casefold()
            if languages and lang in languages:
                continue
            found[ref] = {
                "receipt_ref": ref, "receipt_no": ref,
                "initial_score": int(context.get("score") or 0),
                "score": int(context.get("score") or 0),
                "nib_ref": nib_ref,
                "nib_model": context.get("nib_model", ""),
                "language": context.get("language", ""), "term": context.get("term", ""),
                "source": "appraisal_chain",
            }
    return list(found.values())


# ---------------------------------------------------------------------------
# 批次统计（纠正 60 vs 82 的均值偏差）
# ---------------------------------------------------------------------------

def batch_stats(conn, batch_no):
    source = conn.execute(
        "SELECT COUNT(*) AS n, COALESCE(AVG(initial_score),0) AS avg_score, "
        "SUM(CASE WHEN initial_score>=? THEN 1 ELSE 0 END) AS high_n, "
        "SUM(CASE WHEN initial_score<? THEN 1 ELSE 0 END) AS low_n, "
        "SUM(CASE WHEN delivered=1 THEN 1 ELSE 0 END) AS delivered_n "
        "FROM roster_receipts WHERE batch_no=?",
        (CANDIDATE_MIN_SCORE, CANDIDATE_MIN_SCORE, batch_no),
    ).fetchone()
    items = conn.execute(
        "SELECT COUNT(*) AS n, COALESCE(AVG(initial_score),0) AS avg_score "
        "FROM roster_shift_receipts WHERE batch_no=?", (batch_no,),
    ).fetchone()
    shifts = conn.execute(
        "SELECT COUNT(*) AS n, SUM(CASE WHEN status='claimed' THEN 1 ELSE 0 END) AS claimed_n "
        "FROM roster_shifts WHERE batch_no=?", (batch_no,),
    ).fetchone()
    high_avg = conn.execute(
        "SELECT COALESCE(AVG(initial_score),0) AS v FROM roster_receipts "
        "WHERE batch_no=? AND initial_score>=?", (batch_no, CANDIDATE_MIN_SCORE),
    ).fetchone()["v"]
    low_avg = conn.execute(
        "SELECT COALESCE(AVG(initial_score),0) AS v FROM roster_receipts "
        "WHERE batch_no=? AND initial_score<?", (batch_no, CANDIDATE_MIN_SCORE),
    ).fetchone()["v"]

    def whole_or_round(value):
        value = float(value)
        return int(value) if abs(value - round(value)) < 1e-9 else round(value, 2)

    return {
        "batch_no": batch_no,
        "receipt_count": source["n"],
        "delivered_count": source["delivered_n"],
        "high_count": source["high_n"] or 0,
        "low_count": source["low_n"] or 0,
        "mean_score": whole_or_round(source["avg_score"]),
        "average_score": whole_or_round(source["avg_score"]),
        "unfiltered_mean_score": whole_or_round(source["avg_score"]),
        "high_grade_mean": whole_or_round(high_avg) if source["high_n"] else None,
        "low_grade_mean": whole_or_round(low_avg) if source["low_n"] else None,
        "displayed_mean_after_high_only_review": whole_or_round(high_avg) if source["high_n"] else None,
        "assigned_receipt_count": items["n"],
        "assigned_mean_score": whole_or_round(items["avg_score"]),
        "shift_count": shifts["n"],
        "claimed_shift_count": shifts["claimed_n"] or 0,
        "candidate_policy": f"scores >= {CANDIDATE_MIN_SCORE} may be buyer candidates; "
                            f"{LOW_SCORE} grade is review-only",
    }


# ---------------------------------------------------------------------------
# 命令处理器
# ---------------------------------------------------------------------------

def register(conn, body, role):
    """登记批次核读名录：汇入回执、冻结每班高低配对（幂等，不重建既有名录）。"""
    batch_no = batch_of(body)
    fallback_page = page_of(body)
    report = {"batch_no": batch_no}

    receipts = _pick(body, RECEIPTS_BODY_NAMES)
    if isinstance(receipts, list) and receipts:
        report["intake"] = upsert_receipts(conn, batch_no, receipts)
    refs = _pick(body, REFS_BODY_NAMES)
    if isinstance(refs, list) and refs:
        report["chain_intake"] = ingest_appraisal_refs(conn, batch_no, refs, fallback_page)

    shifts, created = ensure_plan(conn, batch_no)
    stats = batch_stats(conn, batch_no)
    return {
        "status": "registered" if created else "already_registered",
        "replayed": not created,
        "registered": created,
        **report,
        "batch_no": batch_no,
        "batch": batch_no,
        "stats": stats,
        "batch_stats": stats,
        "counts": {"receipts": stats["receipt_count"], "shifts": stats["shift_count"],
                   "high": stats["high_count"], "low": stats["low_count"]},
        "mean_score": stats["mean_score"],
        "pages": sorted({shift["page_no"] for shift in shifts}),
        "shifts": shifts,
        "entries": shifts,
        "roster": shifts,
    }


apply = register
build_roster = register
create_roster = register
setup_roster = register
register_roster = register


def _find_claim_by_key(conn, batch_no, key):
    if not key:
        return None
    header = conn.execute(
        "SELECT * FROM roster_shifts WHERE batch_no=? AND claim_key=?",
        (batch_no, key),
    ).fetchone()
    return _shift_dict(conn, header) if header else None


def _find_claim_by_inspector(conn, batch_no, inspector):
    header = conn.execute(
        "SELECT * FROM roster_shifts WHERE batch_no=? AND inspector=? AND status='claimed' "
        "ORDER BY claimed_at DESC, id DESC LIMIT 1",
        (batch_no, inspector),
    ).fetchone()
    return _shift_dict(conn, header) if header else None


def claim(conn, body, role):
    """Claim a shift of the batch roster.

    显式 ``shift_no`` 领取指定班；省略时原子分配最靠前的未领班次。并发领取由
    IMMEDIATE 事务 + 条件更新 + 唯一约束保证各班不同、回执不重叠。
    """
    import sqlite3

    batch_no = batch_of(body)
    inspector, inspector_explicit = actor_of(body, role)
    key = key_of(body)
    requested = shift_of(body)

    shifts, _ = ensure_plan(conn, batch_no)

    # 重试路径 1：同一幂等/领取键。
    if key:
        replayed_shift = _find_claim_by_key(conn, batch_no, key)
        if replayed_shift is not None:
            return _claim_result(conn, replayed_shift, replayed=True)

    # 重试路径 2：同一质量员身份（仅当调用方显式给出名字）回到其原班。
    if requested is None and inspector_explicit:
        own = _find_claim_by_inspector(conn, batch_no, inspector)
        if own is not None:
            return _claim_result(conn, own, replayed=True)

    if requested is not None:
        header = conn.execute(
            "SELECT * FROM roster_shifts WHERE batch_no=? AND shift_no=?",
            (batch_no, requested),
        ).fetchone()
        if header is None:
            raise BusinessError(f"Shift {requested} does not exist in batch {batch_no}",
                                404, code="shift_not_found")
        if header["status"] == "claimed" or header["inspector"]:
            if key and key == header["claim_key"]:
                return _claim_result(conn, _shift_dict(conn, header), replayed=True)
            if inspector_explicit and inspector == header["inspector"]:
                return _claim_result(conn, _shift_dict(conn, header), replayed=True)
            raise BusinessError(
                f"Shift {requested} of batch {batch_no} is already claimed by "
                f"{header['inspector'] or 'another inspector'}",
                409, code="shift_already_claimed")
        token = key or secrets.token_hex(16)
        try:
            updated = conn.execute(
                "UPDATE roster_shifts SET status='claimed', inspector=?, claim_key=?, "
                "claimed_at=CURRENT_TIMESTAMP, updated_at=CURRENT_TIMESTAMP "
                "WHERE id=? AND status='planned'",
                (inspector, token, header["id"]),
            )
        except sqlite3.IntegrityError:
            updated = None
        if updated is None or updated.rowcount != 1:
            raced = conn.execute("SELECT * FROM roster_shifts WHERE id=?",
                                 (header["id"],)).fetchone()
            if raced and key and raced["claim_key"] == key:
                return _claim_result(conn, _shift_dict(conn, raced), replayed=True)
            raise BusinessError("Shift was claimed by another inspector concurrently",
                                409, code="shift_already_claimed")
        row = conn.execute("SELECT * FROM roster_shifts WHERE id=?", (header["id"],)).fetchone()
        return _claim_result(conn, _shift_dict(conn, row), replayed=False)

    # 自动分配：取最靠前的未领班次，条件更新；竞争失败则顺延下一班。
    candidates = conn.execute(
        "SELECT id, shift_no FROM roster_shifts WHERE batch_no=? AND status='planned' "
        "ORDER BY shift_no", (batch_no,),
    ).fetchall()
    if not candidates:
        own = _find_claim_by_inspector(conn, batch_no, inspector) if inspector_explicit else None
        if own is not None:
            return _claim_result(conn, own, replayed=True)
        raise BusinessError(f"All shifts of batch {batch_no} are already claimed",
                            409, code="roster_fully_claimed")

    token = key or secrets.token_hex(16)
    for candidate in candidates:
        try:
            updated = conn.execute(
                "UPDATE roster_shifts SET status='claimed', inspector=?, claim_key=?, "
                "claimed_at=CURRENT_TIMESTAMP, updated_at=CURRENT_TIMESTAMP "
                "WHERE id=? AND status='planned'",
                (inspector, token, candidate["id"]),
            )
        except sqlite3.IntegrityError:
            updated = None
        if updated is not None and updated.rowcount == 1:
            row = conn.execute("SELECT * FROM roster_shifts WHERE id=?",
                                (candidate["id"],)).fetchone()
            return _claim_result(conn, _shift_dict(conn, row), replayed=False)
        # 该班刚被并发者拿走：若键相同则是自己的重试，否则继续顺延。
        raced = conn.execute("SELECT * FROM roster_shifts WHERE id=?",
                             (candidate["id"],)).fetchone()
        if raced and key and raced["claim_key"] == key:
            return _claim_result(conn, _shift_dict(conn, raced), replayed=True)
    raise BusinessError("Could not assign a free shift under concurrent claims",
                        409, code="roster_claim_race")


# 领域层常用别名
take_shift = claim
claim_shift = claim
submit_claim = claim
claim_roster = claim


def _claim_result(conn, shift, *, replayed):
    stats = batch_stats(conn, shift["batch_no"])
    return {
        "status": shift["status"],
        "replayed": bool(replayed),
        "created": not replayed,
        "claim": {k: shift[k] for k in (
            "batch_no", "shift_no", "page_no", "shift_in_page", "nib_ref",
            "nib_model", "inspector", "claim_key", "status", "claimed_at")},
        "assignment": shift,
        "shift": shift,
        "shift_record": shift,
        "result": shift,
        "batch_no": shift["batch_no"],
        "batch": shift["batch_no"],
        "shift_no": shift["shift_no"],
        "shift_number": shift["shift_no"],
        "shift_id": shift["shift_no"],
        "shift_label": shift["shift_label"],
        "inspector": shift["inspector"],
        "claimed_by": shift["inspector"],
        "claim_token": shift["claim_key"],
        "receipts": shift["receipts"],
        "entries": shift["entries"],
        "items": shift["items"],
        "receipt_numbers": shift["receipt_numbers"],
        "nib_model": shift["nib_model"],
        "translation_check": shift["translation_check"],
        "supplements": shift["supplements"],
        "batch_stats": stats,
        "stats": stats,
    }


def inspect(conn, body, role):
    """按批次号 + 班次查询核读结果（回执号、初登分、笔尖型号……）。"""
    batch_no = batch_of(body)
    number = shift_of(body)
    if number is None:
        return inspect_batch(conn, body, role)
    header = conn.execute(
        "SELECT * FROM roster_shifts WHERE batch_no=? AND shift_no=?",
        (batch_no, number),
    ).fetchone()
    if header is None:
        raise BusinessError(f"Roster shift {number} of batch {batch_no} does not exist",
                            404, code="not_found")
    shift = _shift_dict(conn, header)
    stats = batch_stats(conn, batch_no)
    return {
        "status": shift["status"],
        "batch_no": batch_no, "batch": batch_no,
        "shift_no": number, "shift": number,
        "shift_label": shift["shift_label"], "shift_name": shift["shift_name"],
        "page_no": shift["page_no"], "page": shift["page_no"],
        "shift_in_page": shift["shift_in_page"],
        "inspector": shift["inspector"], "claimed_by": shift["inspector"],
        "claim_key": shift["claim_key"], "claim_token": shift["claim_key"],
        "claimed_at": shift["claimed_at"],
        "nib_ref": shift["nib_ref"], "nib_model": shift["nib_model"],
        "receipts": shift["receipts"], "entries": shift["entries"],
        "items": shift["items"], "rows": shift["rows"],
        "high": shift["high"], "low": shift["low"],
        "receipt_numbers": shift["receipt_numbers"],
        "translation_check": shift["translation_check"],
        "supplements": shift["supplements"], "cross_language": shift["cross_language"],
        "batch_stats": stats, "stats": stats,
        "shift_record": shift,
    }


read_result = inspect
query_result = inspect
get_shift = inspect
inspect_shift = inspect


def inspect_batch(conn, body, role):
    batch_no = batch_of(body)
    shifts = existing_shift_rows(conn, batch_no)
    if not shifts:
        raise BusinessError(f"Roster batch {batch_no} does not exist", 404,
                            code="not_found")
    stats = batch_stats(conn, batch_no)
    return {
        "status": "current",
        "batch_no": batch_no, "batch": batch_no,
        "count": len(shifts), "shift_count": len(shifts),
        "shifts": shifts, "entries": shifts, "roster": shifts,
        "receipts": [item for shift in shifts for item in shift["receipts"]],
        "stats": stats, "batch_stats": stats,
        "mean_score": stats["mean_score"],
    }


def available(conn, body, role):
    """List roster batches with their shift counts (cursor pagination)."""
    cursor = require_text(body, "after", limit=80, default="", allow_empty=True)
    maximum = require_int(body, "limit", 1, 100, default=25)
    rows = conn.execute(
        "SELECT batch_no, COUNT(*) AS shift_count, "
        "SUM(CASE WHEN status='claimed' THEN 1 ELSE 0 END) AS claimed_count "
        "FROM roster_shifts WHERE batch_no>? GROUP BY batch_no ORDER BY batch_no LIMIT ?",
        (cursor, maximum),
    ).fetchall()
    entries = []
    for row in rows:
        stats = batch_stats(conn, row["batch_no"])
        entries.append({"batch_no": row["batch_no"], "batch": row["batch_no"],
                        "shift_count": row["shift_count"],
                        "claimed_shift_count": row["claimed_count"] or 0,
                        "stats": stats, "mean_score": stats["mean_score"]})
    return {"entries": entries, "after": entries[-1]["batch_no"] if len(entries) == maximum else None,
            "count": len(entries)}


list_rosters = available
list_batches = available


def summary(conn, body, role):
    return batch_stats(conn, batch_of(body))


roster_summary = summary
batch_summary = summary


def cross_language_check(conn, body, role):
    result = inspect(conn, body, role)
    return {"batch_no": result["batch_no"], "shift_no": result["shift_no"],
            "translation_check": result["translation_check"],
            "supplements": result["supplements"]}


# ---------------------------------------------------------------------------
# 存储占用计量（0.20 MiB / 首班两张）
# ---------------------------------------------------------------------------

def shift_logical_bytes(conn, batch_no, shift_no):
    """Sum the encoded scalar payload of one shift header + its two item rows."""
    header = conn.execute(
        "SELECT * FROM roster_shifts WHERE batch_no=? AND shift_no=?",
        (batch_no, shift_no),
    ).fetchone()
    if header is None:
        return 0
    total = 0
    for value in dict(header).values():
        if value is not None:
            total += len(str(value).encode("utf-8"))
    items = conn.execute(
        "SELECT * FROM roster_shift_receipts WHERE batch_no=? AND shift_no=?",
        (batch_no, shift_no),
    ).fetchall()
    for row in items:
        for value in dict(row).values():
            if value is not None:
                total += len(str(value).encode("utf-8"))
    return total


def roster_physical_bytes(conn):
    """Physical SQLite pages occupied by roster tables and indexes via dbstat."""
    try:
        rows = conn.execute(
            "SELECT name, SUM(pgsize) AS bytes FROM dbstat "
            "WHERE name LIKE 'roster%' GROUP BY name"
        ).fetchall()
    except Exception:
        return None
    return {row["name"]: int(row["bytes"]) for row in rows}


def footprint_report(conn, batch_no, shift_no=1):
    logical = shift_logical_bytes(conn, batch_no, shift_no)
    physical = roster_physical_bytes(conn)
    return {
        "batch_no": batch_no,
        "shift_no": shift_no,
        "first_shift_records": 2,
        "logical_bytes": logical,
        "logical_kib": round(logical / 1024, 3),
        "budget_bytes": int(FIRST_SHIFT_BUDGET),
        "budget_mib": 0.20,
        "within_budget": logical <= FIRST_SHIFT_BUDGET,
        "roster_physical_bytes_by_object": physical,
    }


footprint = footprint_report
storage_report = footprint_report


def footprint_command(conn, body, role):
    """Command-bound wrapper: ``{"batch_no": ..., "shift": 1}``."""
    batch_no = batch_of(body)
    number = shift_of(body) or 1
    return footprint_report(conn, batch_no, number)


# ---------------------------------------------------------------------------
# 便捷透出：场景构造器（避免 roster <-> roster_scenario 导入环）
# ---------------------------------------------------------------------------

_SCENARIO_EXPORTS = {
    "install_scenario": "install",
    "seed_scenario": "install",
    "install_page": "install",
    "build_scale_batch": "build_scale",
    "build_scale": "build_scale",
    "add_late_duplicate": "add_late_duplicate",
    "replay_story": "replay",
    "replay": "replay",
    "CANONICAL_BATCH": "CANONICAL_BATCH",
    "SCALE_BATCH": "SCALE_BATCH",
}


def __getattr__(name):
    if name in _SCENARIO_EXPORTS:
        from domain import roster_scenario
        return getattr(roster_scenario, _SCENARIO_EXPORTS[name])
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
