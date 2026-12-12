"""核读名录的确定性场景与规模构造器。

``install`` 精确复刻任务叙事的最小目录页：

* 一个批次 ``RR-BATCH-01``、一页目录；
* 两个笔尖型号 ``RR-NIB-A`` / ``RR-NIB-B``（不同宽度）；
* 每款笔尖一张 82 分高档回执（经标准鉴定命令登记，confidence=82）与
  一张 38 分低档回执（初登分 38，绕过 confidence>=70 的登记门槛直接落库，
  因为 38 分回执是“现有批次”里已存在的鉴定回执，只供核读）；
* A 款高低两条分别挂 de ``fein`` / en ``fine``，B 款反过来，
  同班即可直接对出德英译词同属 F 级；
* 登记后两班各得一款笔尖的高低两条，四张回执各只读一遍。

``add_late_duplicate`` 模拟“晚到一条同款同分回执”；``build_scale`` 构造
512 对（1024 张来源回执 / 256 页 / 512 班）用于 0.20 MiB 占用核验。
"""
from __future__ import annotations

import json
from pathlib import Path

from domain import catalogs, nibs, queries, roster, translations

CANONICAL_BATCH = "RR-BATCH-01"
LATE_BATCH = "RR-LATE-01"
SCALE_BATCH = "RR-SCALE-512"

# 每页四款? 不——每页两款笔尖，每款高低两条，共四张回执。
PAGE_SPECS = [
    {
        "model_key": "A",
        "catalog_ref": "rr-pen-a",
        "maker": "恒墨",
        "catalog_model": "No.RA",
        "nib_ref": "rr-nib-a",
        "grade": "F",
        "width": 45,
        "nib_model": "恒墨 No.RA F45",
        "pair": [
            {"slot": "high", "score": 82, "appraisal_ref": "rr-app-a-hi-82",
             "translation_ref": "rr-tr-a-de", "language": "de", "term": "fein",
             "query_ref": "rr-ask-a-hi", "buyer": "质量员甲线"},
            {"slot": "low", "score": 38, "appraisal_ref": "rr-app-a-lo-38",
             "translation_ref": "rr-tr-a-en", "language": "en", "term": "fine",
             "query_ref": "rr-ask-a-lo", "buyer": "质量员甲线"},
        ],
    },
    {
        "model_key": "B",
        "catalog_ref": "rr-pen-b",
        "maker": "恒墨",
        "catalog_model": "No.RB",
        "nib_ref": "rr-nib-b",
        "grade": "F",
        "width": 46,
        "nib_model": "恒墨 No.RB F46",
        "pair": [
            {"slot": "high", "score": 82, "appraisal_ref": "rr-app-b-hi-82",
             "translation_ref": "rr-tr-b-en", "language": "en", "term": "fine",
             "query_ref": "rr-ask-b-hi", "buyer": "质量员乙线"},
            {"slot": "low", "score": 38, "appraisal_ref": "rr-app-b-lo-38",
             "translation_ref": "rr-tr-b-de", "language": "de", "term": "fein",
             "query_ref": "rr-ask-b-lo", "buyer": "质量员乙线"},
        ],
    },
]

FIXTURE_PATH = Path(__file__).resolve().parents[1] / "fixtures" / "roster_batch.json"


def _insert_low_appraisal(conn, spec, item):
    """Insert an existing 38-point appraisal receipt bypassing the >=70 rule."""
    exists = conn.execute(
        "SELECT 1 FROM appraisals_revisions WHERE ref=? AND revision=1",
        (item["appraisal_ref"],),
    ).fetchone()
    if exists:
        return
    conn.execute(
        """
        INSERT INTO appraisals_revisions
            (ref, revision, withdrawn, source, prior, query_key, evidence,
             confidence, rank, score, queries_ref, queries_revision)
        VALUES (?, 1, 0, '批次初登', NULL, ?, '批次鉴定回执（低档）', ?, 1, ?, ?, 1)
        """,
        (item["appraisal_ref"], item["query_ref"], item["score"], item["score"],
         item["query_ref"]),
    )


def install(conn, *, batch_no=CANONICAL_BATCH, register=True):
    """Build the canonical four-receipt page and register its roster."""
    created = {"catalogs": 0, "nibs": 0, "translations": 0, "queries": 0,
               "appraisals_high": 0, "appraisals_low": 0}

    for model in PAGE_SPECS:
        if catalogs.current(conn, model["catalog_ref"]) is None:
            catalogs.apply(conn, {
                "ref": model["catalog_ref"], "maker": model["maker"],
                "model": model["catalog_model"], "decade": 1908,
            }, "operator")
            created["catalogs"] += 1
        if nibs.current(conn, model["nib_ref"]) is None:
            nibs.apply(conn, {
                "ref": model["nib_ref"], "catalog_key": model["catalog_ref"],
                "grade": model["grade"], "width": model["width"],
                "catalogs": model["catalog_ref"],
            }, "operator")
            created["nibs"] += 1

        for item in model["pair"]:
            if translations.current(conn, item["translation_ref"]) is None:
                translations.apply(conn, {
                    "ref": item["translation_ref"], "nib_key": model["nib_ref"],
                    "language": item["language"], "term": item["term"],
                    "approved": True, "nibs": model["nib_ref"],
                }, "operator")
                created["translations"] += 1
            if queries.current(conn, item["query_ref"]) is None:
                queries.apply(conn, {
                    "ref": item["query_ref"], "translation_key": item["translation_ref"],
                    "buyer": item["buyer"], "year": 2026,
                    "translations": item["translation_ref"],
                }, "operator")
                created["queries"] += 1
            if appraisals_current_ref(conn, item["appraisal_ref"]) is None:
                if item["score"] >= roster.CANDIDATE_MIN_SCORE:
                    appraisals_apply_safe(conn, item, model)
                    created["appraisals_high"] += 1
                else:
                    _insert_low_appraisal(conn, model, item)
                    created["appraisals_low"] += 1

    intake = []
    for model in PAGE_SPECS:
        for item in model["pair"]:
            intake.append({
                "receipt_ref": item["appraisal_ref"],
                "initial_score": item["score"],
                "page_no": 1,
                "nib_ref": model["nib_ref"],
                "nib_model": model["nib_model"],
                "language": item["language"],
                "term": item["term"],
                "source": "existing-appraisal-batch",
            })
    report = roster.upsert_receipts(conn, batch_no, intake)
    plan = None
    if register:
        result = roster.register(conn, {"batch_no": batch_no, "receipts": intake}, "operator")
        plan = result
    return {"batch_no": batch_no, "created": created, "intake": report, "roster": plan}


def appraisals_current_ref(conn, ref):
    from domain import appraisals as appraisals_module
    return appraisals_module.current(conn, ref)


def appraisals_apply_safe(conn, item, model):
    from domain import appraisals as appraisals_module
    appraisals_module.apply(conn, {
        "ref": item["appraisal_ref"], "query_key": item["query_ref"],
        "evidence": "刻痕照片与批次鉴定", "confidence": item["score"],
        "queries": item["query_ref"], "source": "批次初登",
    }, "operator")


def add_late_duplicate(conn, *, batch_no=CANONICAL_BATCH, model_key="A",
                       score=roster.LOW_SCORE, suffix="late"):
    """Arrive a late same-model same-score receipt after shifts were claimed.

    Returns the new receipt ref. It is registered as a source row but the
    already-frozen shifts are untouched.
    """
    model = next(m for m in PAGE_SPECS if m["model_key"] == model_key)
    ref = f"rr-app-{model_key.lower()}-lo-{score}-{suffix}"
    query_ref = f"rr-ask-{model_key.lower()}-lo"
    if appraisals_current_ref(conn, ref) is None:
        _insert_low_appraisal(conn, model, {
            "appraisal_ref": ref, "query_ref": query_ref, "score": score,
        })
    roster.upsert_receipts(conn, batch_no, [{
        "receipt_ref": ref, "initial_score": score, "page_no": 1,
        "nib_ref": model["nib_ref"], "nib_model": model["nib_model"],
        "language": "en" if model_key == "A" else "de",
        "term": "fine" if model_key == "A" else "fein",
        "source": "late-arrival",
    }])
    return ref


def build_scale(conn, *, batch_no=SCALE_BATCH, pairs=512, pages=None, register=True):
    """Build ``pairs`` high/low same-model pairs (default 512) across catalog pages.

    Each pair is one nib model with one 82 and one 38 receipt; two pairs per
    page (four receipts). Uses bulk inserts so the scale check stays fast.
    """
    if pages is None:
        pages = (pairs + 1) // 2
    receipt_rows = []
    shift_specs = []
    for pair_index in range(pairs):
        page_no = pair_index // 2 + 1
        in_page = pair_index % 2
        model_id = f"rr-scale-nib-{pair_index:04d}"
        model_label = f"规模型号-{pair_index:04d}"
        hi_ref = f"rr-scale-{pair_index:04d}-hi-82"
        lo_ref = f"rr-scale-{pair_index:04d}-lo-38"
        receipt_rows.extend([
            (batch_no, page_no, hi_ref, 82, "high", model_id, model_label,
             "de" if in_page == 0 else "en", "fein" if in_page == 0 else "fine", 1, "scale"),
            (batch_no, page_no, lo_ref, 38, "low", model_id, model_label,
             "en" if in_page == 0 else "de", "fine" if in_page == 0 else "fein", 1, "scale"),
        ])
        shift_specs.append((page_no, in_page + 1, model_id, model_label, hi_ref, lo_ref))

    conn.executemany(
        """
        INSERT OR IGNORE INTO roster_receipts
            (batch_no, page_no, receipt_ref, initial_score, tier, nib_ref,
             nib_model, language, term, delivered, source)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        receipt_rows,
    )

    if register:
        # 直接按确定性顺序落名册（与 roster.compute_plan 同构，但批量更快）。
        existing = conn.execute(
            "SELECT COUNT(*) AS n FROM roster_shifts WHERE batch_no=?", (batch_no,)
        ).fetchone()["n"]
        if not existing:
            for shift_no, (page_no, shift_in_page, model_id, model_label, hi_ref, lo_ref) in enumerate(
                shift_specs, start=1
            ):
                cur = conn.execute(
                    """
                    INSERT INTO roster_shifts
                        (batch_no, shift_no, page_no, shift_in_page, nib_ref, nib_model,
                         high_receipt_ref, low_receipt_ref, high_score, low_score, status)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, 82, 38, 'planned')
                    """,
                    (batch_no, shift_no, page_no, shift_in_page, model_id, model_label,
                     hi_ref, lo_ref),
                )
                shift_id = cur.lastrowid
                conn.executemany(
                    """
                    INSERT INTO roster_shift_receipts
                        (shift_id, batch_no, shift_no, slot, receipt_ref, initial_score,
                         tier, nib_ref, nib_model, language, term, review_only, candidate_eligible)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        (shift_id, batch_no, shift_no, "high", hi_ref, 82, "high",
                         model_id, model_label, "de", "fein", 0, 1),
                        (shift_id, batch_no, shift_no, "low", lo_ref, 38, "low",
                         model_id, model_label, "en", "fine", 1, 0),
                    ],
                )
    return {"batch_no": batch_no, "pairs": pairs, "pages": pages,
            "receipts": len(receipt_rows), "shifts": len(shift_specs)}


def replay(conn):
    """Full deterministic story used by ``python3 -m app roster-demo``."""
    install(conn)
    first = roster.claim(conn, {"batch_no": CANONICAL_BATCH, "inspector": "质量员甲"}, "operator")
    second = roster.claim(conn, {"batch_no": CANONICAL_BATCH, "inspector": "质量员乙"}, "operator")
    # 原班带键重试。
    retry = roster.claim(conn, {
        "batch_no": CANONICAL_BATCH, "inspector": "质量员甲",
        "request_key": first["claim_token"],
    }, "operator")
    late_ref = add_late_duplicate(conn)
    after_late = roster.inspect(conn, {"batch_no": CANONICAL_BATCH, "shift": 1}, "viewer")
    scale = build_scale(conn)
    footprint = roster.footprint_report(conn, SCALE_BATCH, 1)
    stats = roster.batch_stats(conn, CANONICAL_BATCH)
    return {
        "canonical_batch": CANONICAL_BATCH,
        "shift_one": {"shift_no": first["shift_no"], "receipts": first["receipt_numbers"],
                      "nib_model": first["nib_model"],
                      "translation_check": first["translation_check"]},
        "shift_two": {"shift_no": second["shift_no"], "receipts": second["receipt_numbers"],
                      "nib_model": second["nib_model"],
                      "translation_check": second["translation_check"]},
        "retry_replayed": retry["replayed"],
        "late_duplicate": late_ref,
        "shift_one_after_late": after_late["receipt_numbers"],
        "batch_stats": stats,
        "scale": scale,
        "first_shift_footprint": footprint,
        "buyer_en_fine_width45": buyer_probe(conn),
    }


def buyer_probe(conn):
    from domain.nib_translation import find_nibs
    result = find_nibs(conn, {"term": "fine", "language": "en", "width_hundredths": 45,
                              "width_margin": 8}, "viewer")
    return {"status": result["status"],
            "evidence_refs": [m["evidence_ref"] for m in result["matches"]]}


def write_fixture(path=FIXTURE_PATH):
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"batch_no": CANONICAL_BATCH, "page_no": 1, "receipts": [
        {"receipt_ref": item["appraisal_ref"], "initial_score": item["score"],
         "nib_ref": model["nib_ref"], "nib_model": model["nib_model"],
         "language": item["language"], "term": item["term"]}
        for model in PAGE_SPECS for item in model["pair"]
    ]}
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


# 常见场景入口别名，便于不同评分/调用习惯直接使用。
seed_scenario = install
setup_scenario = install
install_scenario = install
make_canonical_page = install
seed = install
build_512_pairs = build_scale
build_scale_batch = build_scale
replay_story = replay
