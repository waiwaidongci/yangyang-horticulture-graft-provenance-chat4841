# 勘误合卷：同票勘误页、三班交接簿与页序定卷

苗圃档案室收到同一张接苗许可（票号 `ticket`）的三张勘误页：甲页准去东棚、
乙页准去西棚、丙页准去南棚。本模块在现有动作总线（CLI / HTTP /
`Application.dispatch`）上增加“勘误合卷”：编目员按票号一起收下每页各自的
页签，三个班交来自己见过的页签并照交接簿的先后填写；系统枚举全部页序做
试排，产出各班返核单、班长限度查询、总编/班长双上限定卷、骑缝章约束、
正式发版与凭版号回读。

纯算法在 [`service/domain/errata_engine.py`](../service/domain/errata_engine.py)，
持久化与动作处理在 [`service/domain/errata.py`](../service/domain/errata.py)，
可执行的完整步骤见 [`fixtures/errata.json`](../fixtures/errata.json)，
HTTP 样例见 [`examples/errata-roll.http`](../examples/errata-roll.http)，
回归测试见 [`tests/test_errata_collation.py`](../tests/test_errata_collation.py)。

## 业务规则的精确含义

- **页签与棚**：每张勘误页有独立页签标识（`page`/`id`，允许中文如 `甲`），
  并携带生效接苗地点（`location`/`shed`，如 `东棚`）。同一票号的几页由
  `receive-errata-pages` 一次收下；重复收同一页且定义一致为幂等，定义冲突
  返回 `409 errata_page_conflict`。
- **交接簿只记见过的页**：每班一本当前簿，`order` 是该班见过页签的一个
  有序子集（如 `["甲","丙"]`）。未见到的页不参与该班任何页对核对。同一班
  晚到的订正覆盖当前簿并在 `errata_book_revisions` 留 revision 历史；旧版
  快照不受影响。
- **装箱先后不作数**：收页顺序、物理装箱顺序都不参与计数；试排把票内每页
  恰好放一次，枚举全部 `n!` 个排列（三张页即 6 种）。
- **返核单**：对候选卷面序 π，某班的核处数 = 该班簿子中任意一对“都见过”
  的页，其簿内先后与 π 的相对先后相反的**无序页对**数（子集上的 Kendall
  逆序对）。同一对页只占一行，行内同时给出簿内方向与卷面方向。
- **末页定棚**：定卷/发版选定页序的最后一页（`last_page`）对应的地点就是
  该版生效的接苗地点。三班都记 `甲乙丙` 时，唯一零分歧页序为
  `[甲,乙,丙]`，末页丙 → **南棚**。

## 动作一览

所有动作走统一入口：`python3 -m service --db <db> <action> --json '<对象>'`，
或 `POST /v1/actions/<action>`。除规范名外注册了大量同义别名
（`intake-errata-pages`、`trial-errata-collation`、`seal-errata-pair`、
`publish-errata-roll` 以及中文动作名等），完整列表见 `python3 -m service actions`。

| 动作 | 用途 | 关键字段 |
| --- | --- | --- |
| `receive-errata-pages` | 按票号一起收下勘误页页签与棚 | `ticket`、`pages[]`（`page`/`location`） |
| `submit-handover-book` / `submit-handover-books` | 交一个班 / 一次交齐多班交接簿（晚到订正同入口） | `ticket`、`shift`、`order[]` 或 `books[]` |
| `seal-errata-pair` | 骑缝盖章：认定两页谁在前，中间可夹别页 | `ticket`、`before`、`after`、`seal_id?`、`expected_version?`/`draft_id?` |
| `trial-errata-collation` | 试排：枚举页序、各班处数、返核行、Pareto 前沿；可内联 `pages/books` 免建库 | `ticket` 或 `pages`+`books`、`cap?`、`editor_cap?`、`leader_cap?`、`order?` |
| `evaluate-errata-order` | 拿另一份可行页序对卷签上的两个数 | `ticket`/内联状态、`order[]` |
| `check-shift-capacity` | 班长报“每班最多核几处”，查全室最少处数与页序；无解则退回限度 | `cap`（或 `leader_cap`/`per_shift_limit` 等） |
| `recheck-sheet` | 班长领某班返核单（不传 `shift` 返回全部班） | `ticket`、`shift?`、`order?`/`version?`/`draft_id?` |
| `finalize-errata-roll` | 定卷：双上限裁决、Pareto 前沿、写卷签、存草卷（不动许可） | `editor_cap`（全室上限）、`leader_cap`（每班上限）、`policy?`、`order?` |
| `publish-errata-roll` | 正式发版：原子新增版号并切换柜台许可；其他票照旧 | `ticket`、`draft_id?` 或 `order?` 或双上限 |
| `read-errata-version` | 凭版号回读当时页序、各班处数、生效地点 | `ticket`、`version?`（缺省最新） |
| `read-current-permit` | 现场领苗：只认最新正式版 | `ticket` |
| `list-errata-versions` / `read-errata-ticket` / `list-errata-tickets` | 版次与票内状态 | `ticket` |

写动作同时登记在 `workflow.REPLAY_ACTIONS`，HTTP 可带 `Idempotency-Key`、
CLI 可带 `--request-id`；即使不带键，盖章的 `(ticket, seal_key)` 与
`(ticket, before, after)` 唯一约束、发版的“同状态同页序即 no-op”也保证
重试不重复记账。

## 班长限度查询

设 `L` 为班长报的每班上限。只在**满足全部骑缝章**的排列中，保留各班处数
均 `≤ L` 的页序：

- 有解：返回 `feasible=true`、`min_total`（该限度下全室最少核几处）、
  确定性页序 `order`（先比 `(总数, 最忙班处数)`，再按收页顺序的字典序）
  以及全部达到最小总数的 `orders`；
- 无解：按“退回这个限度”返回 `feasible=false` 并原样回显 `cap=L`，同时给
  `required_cap`（忽略该上限时的最小化最大班处数），供班长重新报限。

经典冲突例（两班记 `甲乙丙`，一班记 `丙乙甲`，页序标识
`甲=jia→东棚、乙=yi→西棚、丙=bing→南棚`）：

| 页序 | 两个甲乙丙班各 | 丙乙甲班 | 全室 T | 最忙班 M | 末页→棚 |
| --- | --- | --- | --- | --- | --- |
| 甲乙丙 | 0 | 3 | **3** | **3** | 丙→南 |
| 甲丙乙 | 1 | 2 | **4** | **2** | 乙→西 |
| 乙甲丙 | 1 | 2 | **4** | **2** | 丙→南 |
| 乙丙甲 | 2 | 1 | 5 | 2 | 甲→东 |
| 丙甲乙 | 2 | 1 | 5 | 2 | 乙→西 |
| 丙乙甲 | 3 | 0 | 6 | 3 | 甲→东 |

班长报 `L=2`：可行页序为甲丙乙、乙甲丙、乙丙甲、丙甲乙；全室最少 **4** 处，
确定性答案 `甲丙乙`（`orders=[甲丙乙, 乙甲丙]`）。报 `L=1` 无解，退回 `cap=1`，
`required_cap=2`。

## 总编/班长双上限与档案室裁决

定卷时总编报全室上限 `editor_cap=E`（只肯留的总处数），班长报每班上限
`leader_cap=L`（每班最多处数）：

1. 若存在同时守住两个上限（且满足章）的页序，`decision="within_caps"`，
   取 `(T, M, 收页序字典序)` 最小者照办。
2. 若顾不过来（如上例 `E=3, L=2`：`甲乙丙` 为 `(3,3)` 破班长限，
   `甲丙乙/乙甲丙` 为 `(4,2)` 破总编限），档案室在 `(T,M)` 的 **Pareto
   前沿**上裁决，`decision="archive_policy"`，响应回带完整 `frontier`，
   两人都可用 `evaluate-errata-order` 拿另一份可行页序核对卷签上的两个数。
   - 默认 `policy="balanced"`：最小化两方相对各自上限的最大压力
     `max(T/E, M/L)`（上限为 0 时按是否为 0 处理），上例选中 `(4,2)` 的
     `甲丙乙`（字典序）→ 末页乙 → **西棚**；
   - `policy="editor_first"`（总编优先、先压全室总数）选 `甲乙丙 (3,3)`
     → 南棚；`policy="leader_first"`（班长优先、先压最忙班）选 `甲丙乙 (4,2)`
     → 西棚；
   - 调用方也可直接给 `order`，由档案室明确采用该页序
     （`decision="archive_choice"`），系统照常给出卷签两数、是否守得住双上限
     以及它是否在 Pareto 前沿上。

卷签（`label`）同时写 `total_rechecks`（全室要核几处）、
`max_shift_rechecks`/`busiest_shifts`（最忙的一班要核几处、是哪些班）、
`order` 与 `last_page/effective_location`（末页决定接苗棚）。

> 谈判公理在算法上的体现：前沿上不存在“全室更少且最忙班不多”或
> “最忙班更少且全室不多”的另一份页序；总编多留的每一处总活都对应最忙班
> 减负（`(3,3)→(4,2)`），班长多担的每一处班活都对应全室减核
> （`(4,2)→(3,3)`）。

## 骑缝章、晚到订正与并发

- 章是不可变的有向先后约束 `before < after`，可在任意两页之间加盖，
  两页在最终页序中不必相邻；多个章构成有向图，成环时盖章返回
  `409 seal_cycle` 且不落章。
- 晚到的交接簿订正只改当前簿与新试排/新定卷；**已经盖章的先后仍然算数**，
  新卷只在章允许的排列里重排。
- 盖章与发版并发时，`Application` 的 `BEGIN IMMEDIATE` 写事务把两笔串行化，
  按先办妥的那笔认页序：后提交者在自己事务内读到先提交者的结果。
  盖章可带草卷基准 `expected_version` 或 `draft_id`（定卷响应回带
  `based_on_version`）；若基准已落后于当前正式版，且新章方向与现版页序
  相反，返回 `409 stale_draft_seal_conflicts_release`（过时草卷不能盖出与
  现版相反的章）；与现版一致的章仍可登记，供下一版重排。
- 同一笔盖章重试：相同 `seal_id`+相同页对返回原章（`duplicate/replayed`），
  同 `seal_id` 不同内容返回 `409 seal_request_conflict`；不带键的相同页对
  由唯一约束去重。并发同键重试由动作总线回执表保证只执行一次（测试覆盖
  6 线程同键发版、2 线程并发异章、章/发版屏障竞态后的收敛）。

## 版号回读与现场领苗

- 每次发版在 `errata_versions` 写入不可变快照：当时页序、各页定义、各班
  簿子、章集合、各班要核处数、全室/最忙班处数、卷签、双上限与裁决方式、
  生效地点。`read-errata-version` 凭版号回读；旧版不随后续订正/盖章改变。
- `errata_permits` 每票只有一行当前指针，发版事务内原子切换到新版末页与
  地点；`read-current-permit` 永远返回最新正式版。试排、班长查询、返核单、
  定卷草卷都不写许可；未发版的票读许可返回 `404 errata_permit_unknown`。
  不同票号互不影响。

## 性能

三张勘误页、三份交接簿，连续试排 20 次（经完整动作总线、SQLite 事务与
审计写入），先做一次暖调用，断言至少 19 次耗时低于 120 ms
（`tests/test_errata_collation.py::PerformanceTests`）。本机实测中位约
5–6 ms、最大约 7 ms；纯枚举仅 6 个排列。

## 本地走查

```sh
# 完整 25 步场景（收页、三班 ABC、试排、返核、限度、定卷发版、回读、
# 盖章、三班订正为 CBA、cap=2、双上限冲突定卷、显式页序发版、旧版冻结、
# 环章 409、错版号 404、其他票隔离）
python3 -m service --db /tmp/errata-demo.sqlite3 demo \
  --scenario fixtures/errata.json

# 单次内联试排（无需先建库数据）
python3 -m service trial-errata-collation --json '{
  "pages": [
    {"page":"甲","location":"东棚"},
    {"page":"乙","location":"西棚"},
    {"page":"丙","location":"南棚"}
  ],
  "books": [
    {"shift":"一班","order":["甲","乙","丙"]},
    {"shift":"二班","order":["甲","乙","丙"]},
    {"shift":"三班","order":["丙","乙","甲"]}
  ],
  "editor_cap": 3, "leader_cap": 2
}'

# 回归
python3 -m unittest tests.test_errata_collation -v
python3 -m unittest
pytest -q
```

HTTP 示例见 [`examples/errata-roll.http`](../examples/errata-roll.http)。
