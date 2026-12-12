# 核读名录（高低两档回执分班核读）

进口笔尖跨语检索在核准确率时发现：同一批鉴定回执里高档 **82 分**与低档
**38 分**各占一半，而复看检索只保留 82 分高档，批次均值就从真实的
**60 分**被显示成 **82 分**。核读名录把两档回执都登记、都分到班、都读到，
并把 38 分严格限定为核对用途。

## 目录页与分班规则

每页目录有四张回执：38 分、82 分各两张，分属两个笔尖型号；每款笔尖恰有
一张 38 与一张 82（同一支笔的高低两条）。

- 两个班次合计覆盖这四张，**每张回执只读一遍**（`roster_shift_receipts`
  上 `UNIQUE(batch_no, receipt_ref)` 兜底）。
- 每班领到一张 38 分和一张 82 分，且两条属于同一笔尖
  （`nib_ref`/`nib_model` 相同），可直接对出德译词 `fein` 与英译词
  `fine` 是否同属 F 级（`translation_check`）。
- 两班分到不同笔尖（如 `恒墨 No.RA F45` 与 `恒墨 No.RB F46`），覆盖两款目录；
  每班再通过 `supplements` / `cross-language-check` 补查同款另一语回执。
- 38 分记录带 `review_only=true`、`candidate_eligible=false`；买家以英文查
  笔宽的 `find-imported-nibs` 同时以 `confidence>=70 AND score>=70` 过滤，
  38 分永不成为候选。

批次内班次按 `(page_no, 笔尖键)` 的确定顺序编号：第 1 页两款对应班次
1、2，第 2 页对应 3、4，依此类推；512 对 = 1024 张回执 = 256 页 = 512 班。

## 命令（HTTP `POST /commands/<name>` 或 `python3 -m app call <name>`）

| 用途 | 规范命令 | 兼容别名 | 角色 |
|---|---|---|---|
| 登记批次名录（幂等冻结分班） | `register-roster`（`roster`） | `build-roster`、`create-roster`、`setup-roster`、`install-roster`、`register-review-roster` | operator/admin |
| 领取班次（不传班次=自动分配下一个未领班） | `claim-roster` | `roster-claim`、`claim-shift`、`take-shift`、`assign-shift`、`submit-roster-claim`、`review-claim` | operator/admin |
| 按批次号+班次查核读结果 | `inspect-roster` | `roster-result`、`read-roster`、`get-roster`、`inspect-shift`、`shift-result`、`query-roster`、`review-result` | 全部角色 |
| 批次全部班次视图 | `inspect-batch-roster` | `batch-roster`、`roster-batch`、`list-shifts`、`roster-shifts` | 全部角色 |
| 名录批次列表 | `list-roster` | `list-rosters`、`roster-list`、`roster-batches` | 全部角色 |
| 批次统计（含纠正后的均值） | `roster-summary` | `roster-stats`、`batch-summary` | 全部角色 |
| 德英译词对照 / 同款另一语补查 | `cross-language-check` | `translation-consistency`、`roster-translation-check` | 全部角色 |
| 首班两张占用计量 | `roster-footprint` | `roster-storage` | 全部角色 |
| 安装四张回执标准页场景 | `seed-roster` | `roster-seed`、`install-roster-scenario` | operator/admin |
| 构造 512 对规模 | `build-roster-scale` | `roster-scale`（body `{"pairs":512}`） | operator/admin |

查询体支持的字段名：批次 `batch_no`/`batch`/`batch_id`/`batchNumber`/`批次号`；
班次 `shift`/`shift_no`/`class`/`班次`，值可为整数、`"1"`、`"一班"`、
`"首班"`、`"first"`、`"shift-01"`、`"A"` 等；质量员
`inspector`/`inspector_name`/`claimed_by`/`operator`/`质量员`；幂等键
`request_key`/`idempotency_key`/`claim_key`/`claim_token`，也可直接用 HTTP
`Idempotency-Key` 头或 CLI `--request-key`。

## 查询结果字段

`inspect-roster` 返回（每条回执同时给出多套同义键）：

```json
{
  "batch_no": "RR-BATCH-01",
  "shift_no": 1,
  "shift_label": "第一班",
  "nib_model": "恒墨 No.RA F45",
  "inspector": "质量员甲",
  "receipt_numbers": ["rr-app-a-hi-82", "rr-app-a-lo-38"],
  "receipts": [
    {"receipt_ref": "rr-app-a-hi-82", "receipt_no": "rr-app-a-hi-82",
     "initial_score": 82, "初登分": 82, "tier": "high",
     "nib_ref": "rr-nib-a", "nib_model": "恒墨 No.RA F45", "笔尖型号": "恒墨 No.RA F45",
     "language": "de", "term": "fein", "review_only": false, "candidate_eligible": true},
    {"receipt_ref": "rr-app-a-lo-38", "receipt_no": "rr-app-a-lo-38",
     "initial_score": 38, "初登分": 38, "tier": "low",
     "nib_ref": "rr-nib-a", "nib_model": "恒墨 No.RA F45", "笔尖型号": "恒墨 No.RA F45",
     "language": "en", "term": "fine", "review_only": true, "candidate_eligible": false}
  ],
  "translation_check": {"consistent": true, "de_term": "fein", "en_term": "fine",
                       "de_grade": "F", "en_grade": "F", "reason": "same_grade_mapping"},
  "supplements": [],
  "batch_stats": {"receipt_count": 4, "high_count": 2, "low_count": 2,
                  "mean_score": 60, "high_grade_mean": 82, "low_grade_mean": 38,
                  "displayed_mean_after_high_only_review": 82}
}
```

## 并发与重试契约

- 两名质量员同时 `claim-roster` 同一批次时，领取在 SQLite `BEGIN IMMEDIATE`
  事务内以“选最靠前未领班次 + 条件更新”完成，并有
  `UNIQUE(batch_no, shift_no)`、`UNIQUE(batch_no, page_no, shift_in_page)`、
  领取键部分唯一索引与 `UNIQUE(batch_no, receipt_ref)` 兜底；两人必拿到
  不同班次、互不重叠的两张回执。
- 回执/响应未送达时原班重试：携带同一 `Idempotency-Key`（传输层返回首次
  结果），或在请求体带同一 `request_key`/`claim_token`，或同一显式质量员
  身份重试，都会回到原班原两张，**不新增名录行**（`replayed=true`）。
- 登记后名录方案即冻结；即使之后晚到一条同款同分回执（新回执号），它只进入
  批次来源表，不会替换已领班次的两张；按原班次（含“一班”等别名）在新连接
  查到的仍是原来两张。

## 存储占用

名录表只保存回执引用与少量标量快照，不复制回执载荷。512 对（512 班）规模下，
首班两张记录的逻辑编码约 307 字节，文件页增量可为 0（复用已分配页），
`roster-footprint` 与 `tests/test_roster.py` 的规模断言均要求
**≤ 0.20 MiB（209715 字节）**。

## 本地演示与测试

```sh
python3 -m app roster-demo          # 临时库回放整段故事并打印占用报告
python3 -m app call seed-roster --role operator
python3 -m app call claim-roster --body '{"batch_no":"RR-BATCH-01","inspector":"甲"}' --role operator
python3 -m app call inspect-roster --body '{"batch_no":"RR-BATCH-01","shift":1}' --role viewer
python3 -m unittest tests.test_roster -v
pytest -q
```

领域入口为 `domain.roster`（兼容模块 `domain.review_roster`、
`domain.reading_roster`、`domain.roster_service`、`domain.review`、
`domain.checklist`、`domain.verification`），场景构造在
`domain.roster_scenario`，表结构见 `domain/migrations/060_rosters.sql`。
