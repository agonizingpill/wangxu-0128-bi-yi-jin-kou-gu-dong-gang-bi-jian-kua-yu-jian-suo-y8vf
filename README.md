# 笔译 · 进口古董钢笔尖跨语检索

进口老钢笔笔尖规格与术语译本 → 附年代与刻痕来源的相同规格候选

## 工作台命令

| 操作 | HTTP / CLI 命令 | 主输入 | 结果字段 |
|---|---|---|---|
| 钢笔目录 | `catalog` | maker, model, decade | rank, score |
| 笔尖规格 | `nib` | catalog_key, grade, width | rank, score |
| 术语译本 | `translation` | nib_key, language, term, approved | rank, score |
| 古董询价 | `query` | translation_key, buyer, year | rank, score |
| 鉴定回执 | `appraisal` | query_key, evidence, confidence | rank, score |
| 核读名录 | `register-roster` / `claim-roster` / `inspect-roster` | batch_no, shift, inspector | 回执号、初登分、笔尖型号、德英译词对照 |

首次启动需要 Python 3.11.2，无需安装依赖。数据库默认写到 `data/service.sqlite3`。

```sh
python3 -m app seed
python3 -m app demo
python3 -m app commands --role operator
python3 -m app call inspect-appraisal --body '{"ref": "app-1908"}' 
python3 -m unittest
pytest -q
docker compose up -d --build --wait
```

HTTP 的 `POST /session` 接收 `role` 与 `password`，业务指令由 `POST /commands/<命令>` 执行。观测、操作、管理角色的本地开发密码依次为 `viewer-demo`、`operator-demo`、`admin-demo`。

每个业务命令都有 `inspect-`、`history-`、`withdraw-` 和 `list-` 对应入口。首次登记使用 0 版；更新携带 `expected_revision`。查询会逐层核对发布或撤回记录。只有管理角色可撤回记录，历史读取限于操作和管理角色。

运行说明见 [HTTP 命令](docs/http.md)、[持久化](docs/persistence.md)、[业务操作](docs/workflow.md)。采用 MIT 许可证。


## 在线接口

按语言对照表归并笔尖级别，并结合笔迹实测允差、目录年代、刻痕证据和批准译本排序。最近候选在厂商和刻痕证据上冲突时保留多项供人工鉴定。

```sh
python3 -m app call find-imported-nibs --body '{"term": "fine", "language": "en", "width_hundredths": 44}'
```

确认数据的在线传播时，查询 `inspect-appraisal` 可读取持久化回执。

## 核读名录（高低两档同班核读）

同一批鉴定回执中 82 分高档与 38 分低档各半；只复看高档会把批次均值从 60
显示成 82。核读名录按目录页把每张 38 分与同款 82 分配成一对、两班分领两款
笔尖，每张回执只读一遍；38 分仅供核对，买家英文查笔宽不作候选。两名质量员
并发领取由数据库原子分班，原班键控重试不新增名录，晚到同款同分回执不改原班。
512 对规模下首班两张新增占用压在 0.20 MiB 内。详见 [docs/roster.md](docs/roster.md)。

```sh
python3 -m app roster-demo
python3 -m app call seed-roster --role operator
python3 -m app call claim-roster --body '{"batch_no":"RR-BATCH-01","inspector":"甲"}' --role operator
python3 -m app call inspect-roster --body '{"batch_no":"RR-BATCH-01","shift":1}' --role viewer
```
