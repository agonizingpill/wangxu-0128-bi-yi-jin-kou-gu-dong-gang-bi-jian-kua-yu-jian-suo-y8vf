"""核读名录契约：高低两档都读、两班分班、并发领取、幂等重试与 0.20 MiB 占用。

覆盖任务叙事的每一条可核验要求：

* 每页四张回执（38/82 各两张），两款笔尖，每款一高一低同班；
* 两班合计覆盖四张、每张只读一遍，两班分到不同笔尖；
* 同班高低两条可直接对出德/英译词等级一致；
* 38 分仅核对，买家英文查笔宽不拿它当候选；
* 按批次号 + 班次查到回执号、初登分、笔尖型号（含中文班次别名）；
* 两人并发领取同批名录拿到不同班次/不同回执；
* 原班重试不新增名录；晚到同款同分回执不改变原班两张；
* 512 对规模下首班两张新增占用 ≤ 0.20 MiB；
* CLI/命令别名与角色权限可用。
"""
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib import request as urlrequest

from domain import roster, roster_scenario, review_roster, reading_roster, roster_service
from domain.nib_translation import find_nibs
from runtime import dispatch, storage, web
from runtime.errors import BusinessError
from tests.support import BusinessCase

ROOT = Path(__file__).resolve().parents[1]
BATCH = roster_scenario.CANONICAL_BATCH
HI_A = "rr-app-a-hi-82"
LO_A = "rr-app-a-lo-38"
HI_B = "rr-app-b-hi-82"
LO_B = "rr-app-b-lo-38"
ALL_FOUR = {HI_A, LO_A, HI_B, LO_B}
BUDGET = 0.20 * 1024 * 1024


def install_fresh():
    directory = tempfile.TemporaryDirectory(prefix="roster-test-")
    path = Path(directory.name) / "roster.sqlite3"
    with storage.transaction(path) as conn:
        report = roster_scenario.install(conn)
    return directory, path, report


class RosterPageTests(BusinessCase):
    kind = "appraisals"

    def setUp(self):
        super().setUp()
        roster_scenario.install(self.conn)

    def _shift(self, number, role="viewer", **extra):
        body = {"batch_no": BATCH, "shift": number, **extra}
        return roster.inspect(self.conn, body, role)

    def test_page_shape_two_scores_per_model_and_every_receipt_once(self):
        stats = roster.batch_stats(self.conn, BATCH)
        self.assertEqual((stats["receipt_count"], stats["high_count"], stats["low_count"]),
                         (4, 2, 2))
        # 原始四张的均值正是叙事中的 60，而不是只留 82 后的 82。
        self.assertEqual(stats["mean_score"], 60)
        self.assertEqual(stats["high_grade_mean"], 82)
        self.assertEqual(stats["low_grade_mean"], 38)
        self.assertEqual(stats["displayed_mean_after_high_only_review"], 82)

        shifts = roster.existing_shift_rows(self.conn, BATCH)
        self.assertEqual([s["shift_no"] for s in shifts], [1, 2])
        assigned = []
        models = []
        for shift in shifts:
            self.assertEqual(len(shift["receipts"]), 2)
            scores = sorted(item["initial_score"] for item in shift["receipts"])
            self.assertEqual(scores, [38, 82])
            nibs = {item["nib_ref"] for item in shift["receipts"]}
            self.assertEqual(len(nibs), 1, "同一支笔的高低两条必须同班")
            assigned.extend(shift["receipt_numbers"])
            models.append(shift["nib_ref"])
        self.assertEqual(set(assigned), ALL_FOUR)
        self.assertEqual(len(assigned), 4, "每张回执只读一遍")
        self.assertNotEqual(models[0], models[1], "两班必须分到不同笔尖")
        self.assertEqual(models, ["rr-nib-a", "rr-nib-b"])

        rows = self.conn.execute(
            "SELECT COUNT(*) AS n FROM roster_shift_receipts").fetchone()["n"]
        self.assertEqual(rows, 4)

    def test_query_by_batch_and_shift_shows_required_fields(self):
        first = self._shift(1)
        self.assertEqual(first["batch_no"], BATCH)
        self.assertEqual(first["shift_no"], 1)
        by_ref = {item["receipt_ref"]: item for item in first["receipts"]}
        self.assertEqual(set(by_ref), {HI_A, LO_A})
        hi = by_ref[HI_A]
        lo = by_ref[LO_A]
        self.assertEqual((hi["receipt_no"], hi["initial_score"], hi["nib_model"]),
                         (HI_A, 82, "恒墨 No.RA F45"))
        self.assertEqual((lo["receipt_no"], lo["initial_score"], lo["nib_model"]),
                         (LO_A, 38, "恒墨 No.RA F45"))
        # 中文字段别名同样可见。
        self.assertEqual(hi["回执号"], HI_A)
        self.assertEqual(hi["初登分"], 82)
        self.assertEqual(hi["笔尖型号"], "恒墨 No.RA F45")

        second = self._shift("二班")
        self.assertEqual(second["shift_no"], 2)
        self.assertEqual(set(second["receipt_numbers"]), {HI_B, LO_B})
        self.assertEqual(self._shift("首班")["shift_no"], 1)
        self.assertEqual(self._shift("shift-2")["shift_no"], 2)

        batch_view = roster.inspect_batch(self.conn, {"batch_no": BATCH}, "viewer")
        self.assertEqual(batch_view["shift_count"], 2)
        self.assertEqual(len(batch_view["receipts"]), 4)

    def test_german_english_terms_match_within_each_shift(self):
        first = self._shift(1)["translation_check"]
        self.assertTrue(first["consistent"], first)
        self.assertEqual((first["de_term"], first["en_term"],
                          first["de_grade"], first["en_grade"]),
                         ("fein", "fine", "F", "F"))
        second = self._shift(2)["translation_check"]
        self.assertTrue(second["consistent"], second)
        # B 班高低两条的语言顺序相反，仍能对出同一 F 级译词。
        self.assertEqual((second["de_term"], second["en_term"]), ("fein", "fine"))

    def test_low_grade_is_review_only_and_never_a_buyer_candidate(self):
        for number in (1, 2):
            shift = self._shift(number, role="operator")
            for item in shift["receipts"]:
                if item["initial_score"] == 38:
                    self.assertTrue(item["review_only"])
                    self.assertFalse(item["candidate_eligible"])
                else:
                    self.assertFalse(item["review_only"])
                    self.assertTrue(item["candidate_eligible"])

        result = find_nibs(
            self.conn, {"term": "fine", "language": "en",
                        "width_hundredths": 45, "width_margin": 8}, "viewer")
        evidence = {match["evidence_ref"] for match in result["matches"]}
        self.assertIn(HI_A, evidence)
        self.assertIn(HI_B, evidence)
        self.assertIn("app-1908", evidence)  # 种子四条链仍在
        self.assertNotIn(LO_A, evidence)
        self.assertNotIn(LO_B, evidence)

        exact = find_nibs(
            self.conn, {"term": "fine", "language": "en",
                        "width_hundredths": 46, "width_margin": 0}, "viewer")
        self.assertEqual({m["evidence_ref"] for m in exact["matches"]}, {HI_B})

    def test_viewer_cannot_claim_but_can_read(self):
        self.assertEqual(self._shift(1, role="viewer")["shift_no"], 1)
        # 角色拦截在 dispatch/HTTP 边界：viewer 领取返回 403 forbidden。
        directory, path, _ = install_fresh()
        self.addCleanup(directory.cleanup)
        with self.assertRaises(BusinessError) as failure:
            dispatch.invoke("claim-roster",
                           {"batch_no": BATCH, "inspector": "x"},
                           "viewer", path)
        self.assertEqual(failure.exception.status, 403)
        self.assertEqual(failure.exception.code, "forbidden")
        record = dispatch.operations()["claim-roster"]
        self.assertIn("operator", record[1])
        self.assertNotIn("viewer", record[1])
        self.assertIn("viewer", dispatch.operations()["inspect-roster"][1])
        # viewer 经 dispatch 读取正常。
        read = dispatch.invoke("inspect-roster", {"batch_no": BATCH, "shift": 1},
                              "viewer", path)
        self.assertEqual(read["shift_no"], 1)

    def test_alias_modules_share_the_same_handler(self):
        self.assertIs(review_roster.claim, roster.claim)
        self.assertIs(reading_roster.register, roster.register)
        self.assertIs(roster_service.inspect_roster, roster.inspect)
        import domain.review as review_mod
        import domain.checklist as checklist_mod
        import domain.verification as verification_mod
        self.assertIs(review_mod.claim, roster.claim)
        self.assertIs(checklist_mod.inspect, roster.inspect)
        self.assertIs(verification_mod.register, roster.register)
        # 场景构造器经模块 __getattr__ 惰性透出。
        self.assertIs(roster.install_scenario, roster_scenario.install)
        self.assertEqual(roster.CANONICAL_BATCH, BATCH)

    def test_shift_alias_parsing_and_alternate_field_names(self):
        conn = self.conn
        self.assertEqual(roster.shift_of({"class": "first"}), 1)
        self.assertEqual(roster.shift_of({"班": "second"}), 2)
        self.assertEqual(roster.shift_of({"shift": "3rd"}), 3)
        self.assertEqual(roster.batch_of({"batchNumber": "B-9"}), "B-9")
        # 用 class 字段 + 英文班次名领取，仍落到第一班。
        result = roster.claim(conn, {"batch": BATCH, "class": "first",
                                    "inspector_name": "别名甲"}, "operator")
        self.assertEqual(result["shift_no"], 1)
        self.assertEqual(result["inspector"], "别名甲")

    def test_each_shift_supplements_same_nib_other_language_receipt(self):
        from domain import appraisals, queries, translations
        # 为 A 款笔尖补一条法语（另一语）同款回执：Shift1 的两条是 de/en。
        translations.apply(self.conn, {
            "ref": "rr-tr-a-fr", "nib_key": "rr-nib-a",
            "language": "fr", "term": "fin", "approved": True,
            "nibs": "rr-nib-a"}, "operator")
        queries.apply(self.conn, {
            "ref": "rr-ask-a-fr", "translation_key": "rr-tr-a-fr",
            "buyer": "补查员", "year": 2026, "translations": "rr-tr-a-fr"}, "operator")
        appraisals.apply(self.conn, {
            "ref": "rr-app-a-fr-82", "query_key": "rr-ask-a-fr",
            "evidence": "刻痕照片", "confidence": 82,
            "queries": "rr-ask-a-fr"}, "operator")

        view = roster.inspect(self.conn, {"batch_no": BATCH, "shift": 1}, "viewer")
        supplement_refs = {item["receipt_ref"] for item in view["supplements"]}
        self.assertIn("rr-app-a-fr-82", supplement_refs)
        check = roster.cross_language_check(
            self.conn, {"batch_no": BATCH, "shift": 1}, "viewer")
        self.assertTrue(check["translation_check"]["consistent"])
        # 补查不改变原班两张。
        self.assertEqual(view["receipt_numbers"], [HI_A, LO_A])


class ClaimConcurrencyAndRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="roster-race-")
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "race.sqlite3"
        with storage.transaction(self.path) as conn:
            roster_scenario.install(conn)

    def test_two_concurrent_dispatch_claims_get_different_receipts(self):
        outcomes = []
        barrier = threading.Barrier(2)

        def claim(name, key):
            def run():
                barrier.wait()
                try:
                    result = dispatch.invoke(
                        "claim-roster",
                        {"batch_no": BATCH, "inspector": name},
                        "operator", self.path, request_key=key,
                    )
                    outcomes.append((name, "ok", result))
                except BusinessError as error:
                    outcomes.append((name, "error", error.code))
            return run

        threads = [
            threading.Thread(target=claim("质量员甲", "race-key-jia")),
            threading.Thread(target=claim("质量员乙", "race-key-yi")),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=20)
            self.assertFalse(thread.is_alive())

        successes = [item for item in outcomes if item[1] == "ok"]
        self.assertEqual(len(successes), 2, outcomes)
        shifts = sorted(item[2]["shift_no"] for item in successes)
        self.assertEqual(shifts, [1, 2])
        receipt_sets = [set(item[2]["receipt_numbers"]) for item in successes]
        self.assertTrue(receipt_sets[0].isdisjoint(receipt_sets[1]))
        self.assertEqual(set().union(*receipt_sets), ALL_FOUR)
        # 各班领到的正是“一高一低且同笔尖”的一对。
        for _, _, result in successes:
            scores = sorted(r["initial_score"] for r in result["receipts"])
            self.assertEqual(scores, [38, 82])
            self.assertEqual(len({r["nib_ref"] for r in result["receipts"]}), 1)

    def test_two_direct_connections_race_without_transport_keys(self):
        results = []
        barrier = threading.Barrier(2)

        def claim(name):
            barrier.wait()
            try:
                with storage.transaction(self.path) as conn:
                    result = roster.claim(
                        conn, {"batch_no": BATCH, "inspector": name}, "operator")
                results.append((name, "ok", result["shift_no"], result["receipt_numbers"]))
            except BusinessError as error:
                results.append((name, "error", error.code, None))

        threads = [threading.Thread(target=claim, args=(f"质检{n}",)) for n in (1, 2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=20)
            self.assertFalse(thread.is_alive())
        self.assertEqual(sum(1 for r in results if r[1] == "ok"), 2, results)
        self.assertEqual(sorted(r[2] for r in results if r[1] == "ok"), [1, 2])
        with storage.transaction(self.path, write=False) as conn:
            claimed = conn.execute(
                "SELECT COUNT(*) AS n FROM roster_shifts WHERE status='claimed'"
            ).fetchone()["n"]
            items = conn.execute(
                "SELECT COUNT(*) AS n FROM roster_shift_receipts").fetchone()["n"]
        self.assertEqual((claimed, items), (2, 4))

    def test_keyed_retry_returns_original_two_and_late_duplicate_does_not_swap(self):
        first = dispatch.invoke(
            "claim-roster", {"batch_no": BATCH, "inspector": "质量员甲"},
            "operator", self.path, request_key="retry-key-jia")
        self.assertEqual(first["shift_no"], 1)
        original = list(first["receipt_numbers"])
        self.assertEqual(set(original), {HI_A, LO_A})

        # 传输层同键同体重试：返回同一份存储结果，不经过处理器、不新增行。
        retry = dispatch.invoke(
            "claim-roster", {"batch_no": BATCH, "inspector": "质量员甲"},
            "operator", self.path, request_key="retry-key-jia")
        self.assertEqual(retry["receipt_numbers"], original)

        # 领域层带键重试同样回到原班，并标记 replayed。
        with storage.transaction(self.path) as conn:
            again = roster.claim(conn, {
                "batch_no": BATCH, "inspector": "质量员甲",
                "request_key": first["claim_token"],
            }, "operator")
            shift_rows = conn.execute(
                "SELECT COUNT(*) AS n FROM roster_shifts WHERE batch_no=?", (BATCH,)
            ).fetchone()["n"]
            item_rows = conn.execute(
                "SELECT COUNT(*) AS n FROM roster_shift_receipts WHERE batch_no=?",
                (BATCH,)).fetchone()["n"]
        self.assertTrue(again["replayed"])
        self.assertEqual(again["receipt_numbers"], original)
        self.assertEqual((shift_rows, item_rows), (2, 4))

        # 晚到一条同款（A 款）同分（38）回执。
        with storage.transaction(self.path) as conn:
            late_ref = roster_scenario.add_late_duplicate(conn)
            self.assertEqual(late_ref, "rr-app-a-lo-38-late")
            view = roster.inspect(conn, {"batch_no": BATCH, "shift": 1}, "viewer")
            registry_count = conn.execute(
                "SELECT COUNT(*) AS n FROM roster_receipts WHERE batch_no=?",
                (BATCH,)).fetchone()["n"]
            assigned_late = conn.execute(
                "SELECT COUNT(*) AS n FROM roster_shift_receipts WHERE receipt_ref=?",
                (late_ref,)).fetchone()["n"]
        self.assertEqual(view["receipt_numbers"], original)
        self.assertEqual(registry_count, 5)
        self.assertEqual(assigned_late, 0)

        # 凭原班次（中文“一班”）在新连接里查到的仍是原来两张。
        with storage.transaction(self.path, write=False) as conn:
            reopened = roster.inspect(conn, {"batch_no": BATCH, "shift": "一班"}, "viewer")
        self.assertEqual(reopened["receipt_numbers"], original)

    def test_explicit_shift_replay_and_cross_inspector_conflict(self):
        with storage.transaction(self.path) as conn:
            a = roster.claim(conn, {"batch_no": BATCH, "shift": 1,
                                   "inspector": "甲"}, "operator")
            self.assertFalse(a["replayed"])
            # 同一质量员无键重试显式班 → 原班。
            again = roster.claim(conn, {"batch_no": BATCH, "shift": 1,
                                        "inspector": "甲"}, "operator")
            self.assertTrue(again["replayed"])
            self.assertEqual(again["receipt_numbers"], a["receipt_numbers"])
            # 另一名质量员抢同一班 → 冲突。
            with self.assertRaises(BusinessError) as failure:
                roster.claim(conn, {"batch_no": BATCH, "shift": 1,
                                    "inspector": "乙"}, "operator")
            self.assertEqual(failure.exception.code, "shift_already_claimed")
            # 第二班仍可领取且拿到 B 款。
            b = roster.claim(conn, {"batch_no": BATCH, "shift": 2,
                                   "inspector": "乙"}, "operator")
            self.assertEqual(set(b["receipt_numbers"]), {HI_B, LO_B})

    def test_idempotency_key_with_different_body_conflicts(self):
        dispatch.invoke("claim-roster",
                        {"batch_no": BATCH, "inspector": "甲"},
                        "operator", self.path, request_key="shared-key")
        with self.assertRaises(BusinessError) as failure:
            dispatch.invoke("claim-roster",
                            {"batch_no": BATCH, "inspector": "乙"},
                            "operator", self.path, request_key="shared-key")
        self.assertEqual(failure.exception.status, 409)


class ScaleFootprintTests(unittest.TestCase):
    def test_512_pairs_first_shift_two_records_within_0_20_mib(self):
        directory = tempfile.TemporaryDirectory(prefix="roster-scale-")
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / "scale.sqlite3"

        # 批次先排到 512 对来源回执（1024 张），此时尚无班次名录记录。
        with storage.transaction(path) as conn:
            report = roster_scenario.build_scale(conn, register=False)
            self.assertEqual((report["pairs"], report["receipts"]), (512, 1024))
            plan = roster.compute_plan(conn, roster_scenario.SCALE_BATCH)
            self.assertEqual(len(plan), 512)

        self._checkpoint(path)
        before = path.stat().st_size

        # 只把首班那两张（加班次头）写入名录，测量文件新增占用。
        with storage.transaction(path) as conn:
            roster._insert_shift(conn, plan[0])
            footprint = roster.footprint_report(
                conn, roster_scenario.SCALE_BATCH, 1)
        self._checkpoint(path)
        after = path.stat().st_size
        file_delta = after - before

        self.assertTrue(footprint["within_budget"], footprint)
        self.assertLessEqual(footprint["logical_bytes"], BUDGET)
        self.assertLessEqual(file_delta, BUDGET,
                             f"first-shift file delta {file_delta} bytes exceeds 0.20 MiB")
        # 首班逻辑载荷仅数百字节；物理页增量也应是个位数页。
        self.assertLess(footprint["logical_bytes"], 4096)
        self.assertLess(file_delta, 64 * 1024, f"file delta={file_delta}")

        with storage.transaction(path, write=False) as conn:
            stats = roster.batch_stats(conn, roster_scenario.SCALE_BATCH)
            first = roster.inspect(conn, {
                "batch_no": roster_scenario.SCALE_BATCH, "shift": 1}, "viewer")
        self.assertEqual(stats["mean_score"], 60)
        self.assertEqual(first["receipt_numbers"],
                         ["rr-scale-0000-hi-82", "rr-scale-0000-lo-38"])

    @staticmethod
    def _checkpoint(path):
        conn = storage.connect(path)
        try:
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        finally:
            conn.close()


class CliAndHttpTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="roster-cli-")
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "cli.sqlite3"

    def _env(self):
        env = dict(os.environ, PYTHONPATH=str(ROOT))
        return env

    def test_cli_lists_commands_and_runs_query_and_retry(self):
        commands = subprocess.run(
            [sys.executable, "-m", "app", "commands", "--role", "operator"],
            cwd=ROOT, env=self._env(), capture_output=True, text=True, timeout=30)
        self.assertEqual(commands.returncode, 0, commands.stderr)
        for name in ("register-roster", "claim-roster", "inspect-roster",
                     "list-roster", "seed-roster"):
            self.assertIn(name, commands.stdout, name)

        help_run = subprocess.run(
            [sys.executable, "-m", "app", "--help"],
            cwd=ROOT, env=self._env(), capture_output=True, text=True, timeout=30)
        self.assertEqual(help_run.returncode, 0, help_run.stderr)
        self.assertIn("roster-demo", help_run.stdout)

        seed = subprocess.run(
            [sys.executable, "-m", "app", "--database", str(self.path),
             "call", "seed-roster", "--body", "{}", "--role", "operator"],
            cwd=ROOT, env=self._env(), capture_output=True, text=True, timeout=60)
        self.assertEqual(seed.returncode, 0, seed.stderr)

        query = subprocess.run(
            [sys.executable, "-m", "app", "--database", str(self.path),
             "call", "inspect-roster",
             "--body", json.dumps({"batch_no": BATCH, "shift": "1"}),
             "--role", "viewer"],
            cwd=ROOT, env=self._env(), capture_output=True, text=True, timeout=30)
        self.assertEqual(query.returncode, 0, query.stderr)
        payload = json.loads(query.stdout)
        self.assertEqual(payload["receipt_numbers"], [HI_A, LO_A])
        scores = {item["initial_score"] for item in payload["receipts"]}
        self.assertEqual(scores, {38, 82})
        self.assertEqual(payload["receipts"][0]["初登分"], 82)
        self.assertEqual(payload["receipts"][1]["笔尖型号"], "恒墨 No.RA F45")

        claim = subprocess.run(
            [sys.executable, "-m", "app", "--database", str(self.path),
             "call", "claim-roster",
             "--body", json.dumps({"batch_no": BATCH, "inspector": "CLI甲"}),
             "--role", "operator", "--request-key", "cli-key-1"],
            cwd=ROOT, env=self._env(), capture_output=True, text=True, timeout=30)
        self.assertEqual(claim.returncode, 0, claim.stderr)
        claimed = json.loads(claim.stdout)
        self.assertEqual(claimed["shift_no"], 1)

        retry = subprocess.run(
            [sys.executable, "-m", "app", "--database", str(self.path),
             "call", "claim-roster",
             "--body", json.dumps({"batch_no": BATCH, "inspector": "CLI甲"}),
             "--role", "operator", "--request-key", "cli-key-1"],
            cwd=ROOT, env=self._env(), capture_output=True, text=True, timeout=30)
        self.assertEqual(retry.returncode, 0, retry.stderr)
        retried = json.loads(retry.stdout)
        self.assertEqual(retried["receipt_numbers"], claimed["receipt_numbers"])

        # 存储计量命令经 dispatch 以 (conn, body, role) 签名调用也能正常工作。
        footprint = dispatch.invoke(
            "roster-footprint", {"batch_no": BATCH, "shift": 1},
            "viewer", self.path)
        self.assertTrue(footprint["within_budget"])
        self.assertLessEqual(footprint["logical_bytes"], BUDGET)

    def test_roster_demo_cli_reports_compliant_footprint(self):
        run = subprocess.run(
            [sys.executable, "-m", "app", "roster-demo"],
            cwd=ROOT, env=self._env(), capture_output=True, text=True, timeout=90)
        self.assertEqual(run.returncode, 0, run.stderr)
        report = json.loads(run.stdout)
        self.assertTrue(report["first_shift_footprint"]["within_budget"])
        self.assertLessEqual(report["first_shift_footprint"]["logical_bytes"], BUDGET)
        self.assertEqual(report["shift_one_after_late"],
                         [HI_A, LO_A])
        self.assertEqual(report["retry_replayed"], True)
        self.assertEqual(report["scale"]["shifts"], 512)

    def test_http_session_claim_query_and_header_idempotency(self):
        old_db = os.environ.get("SERVICE_DATABASE")
        os.environ["SERVICE_DATABASE"] = str(self.path)
        try:
            with storage.transaction(self.path) as conn:
                roster_scenario.install(conn)
            server = ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = f"http://127.0.0.1:{server.server_address[1]}"
            try:
                session = self._post(base + "/session",
                                     {"role": "operator", "password": "operator-demo"})
                token = session["token"]
                headers = {"Authorization": f"Bearer {token}",
                           "Content-Type": "application/json",
                           "Idempotency-Key": "http-roster-key-1"}
                body = json.dumps({"batch_no": BATCH, "inspector": "HTTP甲"}).encode()
                first = self._post(base + "/commands/claim-roster", body, headers)
                self.assertEqual(first["shift_no"], 1)
                again = self._post(base + "/commands/claim-roster", body, headers)
                self.assertEqual(again["receipt_numbers"], first["receipt_numbers"])

                query_headers = {"Authorization": f"Bearer {token}"}
                queried = self._post(
                    base + "/commands/inspect-roster",
                    json.dumps({"batch_no": BATCH, "shift": 1}).encode(), query_headers)
                self.assertEqual(queried["receipt_numbers"], first["receipt_numbers"])
                self.assertEqual({r["initial_score"] for r in queried["receipts"]},
                                 {38, 82})
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)
        finally:
            if old_db is None:
                os.environ.pop("SERVICE_DATABASE", None)
            else:
                os.environ["SERVICE_DATABASE"] = old_db

    @staticmethod
    def _post(url, payload, headers=None):
        if isinstance(payload, dict):
            data = json.dumps(payload).encode()
            headers = {"Content-Type": "application/json", **(headers or {})}
        else:
            data = payload
            headers = headers or {}
        request = urlrequest.Request(url, data=data, headers=headers, method="POST")
        try:
            with urlrequest.urlopen(request, timeout=15) as response:
                return json.loads(response.read().decode("utf-8"))
        except Exception as error:  # pragma: no cover - surface transport failures
            if hasattr(error, "read"):
                raise AssertionError(error.read().decode("utf-8")) from error
            raise


if __name__ == "__main__":
    unittest.main()
