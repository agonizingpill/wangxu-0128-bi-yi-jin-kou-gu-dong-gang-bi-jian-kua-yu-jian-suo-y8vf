# 请求字段和参照关系

- `catalog` 读取 maker, model, decade，关联 无外部记录。示例请求 `{"ref": "pen-1908", "maker": "恒墨", "model": "No.4", "decade": 1908}`。
- `nib` 读取 catalog_key, grade, width，关联 catalogs。示例请求 `{"ref": "nib-1908", "catalog_key": "pen-1908", "grade": "F", "width": 45, "catalogs": "pen-1908"}`。
- `translation` 读取 nib_key, language, term, approved，关联 nibs。示例请求 `{"ref": "tr-1908", "nib_key": "nib-1908", "language": "de", "term": "fein", "approved": true, "nibs": "nib-1908"}`。
- `query` 读取 translation_key, buyer, year，关联 translations。示例请求 `{"ref": "ask-1908", "translation_key": "tr-1908", "buyer": "沐藏", "year": 2026, "translations": "tr-1908"}`。
- `appraisal` 读取 query_key, evidence, confidence，关联 queries。示例请求 `{"ref": "app-1908", "query_key": "ask-1908", "evidence": "刻痕照片", "confidence": 94, "queries": "ask-1908"}`。

## 核读名录（060_rosters 迁移）

- `register-roster`（别名 `roster`/`build-roster`）读取 `batch_no`（或 `batch`/`批次号`）与可选 `receipts`/`appraisal_refs`，把批次回执按 `page_no`、笔尖型号分组，冻结“一款笔尖一张 38 + 一张 82”的班次方案；重复登记返回既有名录（`replayed=true`）。
- `claim-roster` 读取 `batch_no`、可选 `shift`（整数/`一班`/`首班`/`first`/`class`）、`inspector`（或 `inspector_name`/`claimed_by`/`质量员`）、`request_key`（或 `claim_key`/`claim_token`）。不传班次时原子领取最靠前的未领班；并发领取各班不同。
- `inspect-roster` 按 `batch_no` + `shift` 返回每班两张回执的 `receipt_ref`（回执号）、`initial_score`（初登分）、`nib_model`（笔尖型号），以及 `translation_check`（德/英译词等级一致性）与 `supplements`（同款另一语补查）。
- `list-roster` 列批次；`inspect-batch-roster` 列批次全部班次；`roster-summary` 给 `mean_score`（38/82 各半时为 60）与只看高档的 `displayed_mean_after_high_only_review`（82）；`roster-footprint` 计量首班两张占用（预算 0.20 MiB）。
- 38 分回执 `review_only=1`、`candidate_eligible=0`，且 `find-imported-nibs` 以 `confidence>=70 AND score>=70` 排除，不能成为买家英文查笔宽候选。完整契约见 [roster.md](roster.md)。
