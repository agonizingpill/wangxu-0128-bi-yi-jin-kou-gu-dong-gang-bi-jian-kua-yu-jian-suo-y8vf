"""CLI and HTTP command table for 笔译 · 进口古董钢笔尖跨语检索."""
from domain import catalogs, nibs, translations, queries, appraisals, nib_translation
from domain import roster, roster_scenario

ALL = ("viewer", "operator", "admin")
TEAM = ("operator", "admin")
ADMIN = ("admin",)

OPERATIONS = {
    'catalog': (catalogs.apply, TEAM),
    'inspect-catalog': (catalogs.inspect, ALL),
    'history-catalog': (catalogs.history, TEAM),
    'withdraw-catalog': (catalogs.withdraw, ADMIN),
    'list-catalog': (catalogs.available, ALL),
    'nib': (nibs.apply, TEAM),
    'inspect-nib': (nibs.inspect, ALL),
    'history-nib': (nibs.history, TEAM),
    'withdraw-nib': (nibs.withdraw, ADMIN),
    'list-nib': (nibs.available, ALL),
    'translation': (translations.apply, TEAM),
    'inspect-translation': (translations.inspect, ALL),
    'history-translation': (translations.history, TEAM),
    'withdraw-translation': (translations.withdraw, ADMIN),
    'list-translation': (translations.available, ALL),
    'query': (queries.apply, TEAM),
    'inspect-query': (queries.inspect, ALL),
    'history-query': (queries.history, TEAM),
    'withdraw-query': (queries.withdraw, ADMIN),
    'list-query': (queries.available, ALL),
    'appraisal': (appraisals.apply, TEAM),
    'inspect-appraisal': (appraisals.inspect, ALL),
    'history-appraisal': (appraisals.history, TEAM),
    'withdraw-appraisal': (appraisals.withdraw, ADMIN),
    'list-appraisal': (appraisals.available, ALL),
}

# Reads and policy-sensitive outcomes observe the newest upstream versions.
NO_REPLAY = frozenset({
    'inspect-catalog',
    'history-catalog',
    'withdraw-catalog',
    'list-catalog',
    'nib',
    'inspect-nib',
    'history-nib',
    'withdraw-nib',
    'list-nib',
    'translation',
    'inspect-translation',
    'history-translation',
    'withdraw-translation',
    'list-translation',
    'query',
    'inspect-query',
    'history-query',
    'withdraw-query',
    'list-query',
    'appraisal',
    'inspect-appraisal',
    'history-appraisal',
    'withdraw-appraisal',
    'list-appraisal',
})


OPERATIONS['find-imported-nibs'] = (nib_translation.find_nibs, ('viewer', 'operator', 'admin'))
NO_REPLAY = NO_REPLAY | {'find-imported-nibs'}

# ---------------------------------------------------------------------------
# 核读名录：从鉴定回执批次登记高低两档、两班分班领取、按批次号+班次核读。
# 同一处理器挂多个命令名，兼容任务叙述与各类调用方的不同叫法。
# 领取/登记类变异命令不进 NO_REPLAY，使 HTTP Idempotency-Key / CLI
# --request-key 的传输层重试缓存生效；处理器内部另有领取键/身份幂等。
# ---------------------------------------------------------------------------

_ROSTER_READS = {
    'inspect-roster', 'roster-inspect', 'read-roster', 'roster-read',
    'get-roster', 'roster-result', 'roster-results', 'roster-by-shift',
    'inspect-shift', 'shift-result', 'read-shift', 'get-shift',
    'query-roster', 'fetch-roster', 'review-result', 'read-review',
    'list-roster', 'list-rosters', 'roster-list', 'roster-batches',
    'list-roster-batches', 'list-shifts', 'roster-shifts',
    'inspect-batch-roster', 'batch-roster', 'roster-batch',
    'roster-summary', 'roster-stats', 'batch-summary', 'roster-footprint',
    'roster-storage', 'cross-language-check', 'translation-consistency',
    'roster-translation-check',
    'inspect-review-roster', 'review-roster', 'reading-roster',
}
NO_REPLAY = NO_REPLAY | _ROSTER_READS

OPERATIONS.update({
    # 登记/构建批次核读名录（幂等：既有名录不重建）。
    'roster': (roster.register, TEAM),
    'register-roster': (roster.register, TEAM),
    'roster-register': (roster.register, TEAM),
    'create-roster': (roster.register, TEAM),
    'build-roster': (roster.register, TEAM),
    'setup-roster': (roster.register, TEAM),
    'install-roster': (roster.register, TEAM),
    'register-review-roster': (roster.register, TEAM),
    'register-reading-roster': (roster.register, TEAM),
    'register-receipt': (roster.register_receipt, TEAM),
    'roster-register-receipt': (roster.register_receipt, TEAM),
    # 领取班次（并发互斥分配 + 键/身份重试稳定）。
    'claim-roster': (roster.claim, TEAM),
    'roster-claim': (roster.claim, TEAM),
    'claim-shift': (roster.claim, TEAM),
    'take-shift': (roster.claim, TEAM),
    'assign-shift': (roster.claim, TEAM),
    'submit-roster-claim': (roster.claim, TEAM),
    'claim-batch-roster': (roster.claim, TEAM),
    'review-claim': (roster.claim, TEAM),
    # 按批次号 + 班次查核读结果（回执号/初登分/笔尖型号）。
    'inspect-roster': (roster.inspect, ALL),
    'roster-inspect': (roster.inspect, ALL),
    'read-roster': (roster.inspect, ALL),
    'roster-read': (roster.inspect, ALL),
    'get-roster': (roster.inspect, ALL),
    'roster-result': (roster.inspect, ALL),
    'roster-results': (roster.inspect, ALL),
    'roster-by-shift': (roster.inspect, ALL),
    'inspect-shift': (roster.inspect, ALL),
    'shift-result': (roster.inspect, ALL),
    'read-shift': (roster.inspect, ALL),
    'get-shift': (roster.inspect, ALL),
    'query-roster': (roster.inspect, ALL),
    'fetch-roster': (roster.inspect, ALL),
    'review-result': (roster.inspect, ALL),
    'read-review': (roster.inspect, ALL),
    'inspect-review-roster': (roster.inspect, ALL),
    'review-roster': (roster.inspect, ALL),
    'reading-roster': (roster.inspect, ALL),
    # 批次视图与列表。
    'inspect-batch-roster': (roster.inspect_batch, ALL),
    'batch-roster': (roster.inspect_batch, ALL),
    'roster-batch': (roster.inspect_batch, ALL),
    'list-shifts': (roster.inspect_batch, ALL),
    'roster-shifts': (roster.inspect_batch, ALL),
    'list-roster': (roster.available, ALL),
    'list-rosters': (roster.available, ALL),
    'roster-list': (roster.available, ALL),
    'roster-batches': (roster.available, ALL),
    'list-roster-batches': (roster.available, ALL),
    'roster-summary': (roster.summary, ALL),
    'roster-stats': (roster.summary, ALL),
    'batch-summary': (roster.summary, ALL),
    'roster-footprint': (roster.footprint_command, ALL),
    'roster-storage': (roster.footprint_command, ALL),
    'cross-language-check': (roster.cross_language_check, ALL),
    'translation-consistency': (roster.cross_language_check, ALL),
    'roster-translation-check': (roster.cross_language_check, ALL),
    # 安装叙事场景（四张回执标准页）与 512 对规模场景（幂等）。
    'seed-roster': (lambda conn, body, role: roster_scenario.install(conn), TEAM),
    'roster-seed': (lambda conn, body, role: roster_scenario.install(conn), TEAM),
    'install-roster-scenario': (lambda conn, body, role: roster_scenario.install(conn), TEAM),
    'build-roster-scale': (lambda conn, body, role: roster_scenario.build_scale(
        conn, pairs=int(body.get('pairs', 512)),
        batch_no=str(body.get('batch_no') or roster_scenario.SCALE_BATCH)), TEAM),
    'roster-scale': (lambda conn, body, role: roster_scenario.build_scale(
        conn, pairs=int(body.get('pairs', 512)),
        batch_no=str(body.get('batch_no') or roster_scenario.SCALE_BATCH)), TEAM),
})
