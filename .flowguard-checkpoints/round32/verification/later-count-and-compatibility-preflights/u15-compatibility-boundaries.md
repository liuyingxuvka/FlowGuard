# U15a/b/d 记录年龄预检

按 `0473f1da` 承认的源码只读核查。对照 PLAN-rev3 §2.1、§4 及 3.2–3.7、原 PLAN 的 U15a–d，以及 R20261208-0c0a、R20261209-a368、R20261209-61c9、R20261209-bcbb、R20261209-99a2、R126。仅合成 Git 和微型解析器探针，本轮未改产品或测试文件，未跑套件。

## 修订覆盖

- U15a/b/d 缩为 Git 推导的 known-entry ageing，目的为未答问题的提醒。按现有 `act = "ask"` 入口聚焦，`fix`／`leave`／`ignore` 原语义与输出保持。对照方案在 `show` 和 `check --static --all` 出完整事实，在简报已有 K 项内表达，不追加每次运行的独立栏目或 red，不进入 R126 历史存量。继续使用 U3b 的记录路径，作用仅限真实保存行为。
- 旧 `known confirm`、`docs --confirm`、known 显式 `pin`、文档标记 pin 都取消。已发布 7.0 的 saved inputs 留原语义，`pin` 仍为未知 known 输入，既有解析拒绝与命令帮助维持。删除原 `explicit_pin_wins` 和 `known_confirm_writes_pin` 的要求，换成不增 key/操作、不改写文件、借 Git 记录更新恢复对照。保留 `known add` 无 pin、既有 touched known 单行测试。
- `act = "reviewed"` 永不参加年龄推导。原结构视图按 `health.review_proof` 和 `review_matches` 判断，`structure-v1:` 数据、sites 顺序、成员源字节与 freshness 照旧。代码注释让普通 known 功能指纹不变，不据此改写审查 fingerprint 的源字节契约。

## 可复用 owner

| 责任 | 已有位置 |
| --- | --- |
| 读取、验证 known 以及 Git 版本 | `intent/sources.py` 的 `_bytes_at`、`_held`、`_read_catalog`、`_known_entry`，以及 `KNOWN_KEYS`、`Known` |
| 现状、历史用同一 site 意义 | `sources._site_names`、`site_resolver`、`catalog_sites`、`_named_at_baseline`，`_declarations` 负责无 map const 节点的模块级声明。Prisma/SQL 走现有 schema facts 与 `_sql_site`，类字段按绑定事实取证。不能选择第一条含同名字符串的 SQL 行 |
| 旧 source facts 与缓存 | `structure/api.py` 的 `_baseline_bytes`、`_baseline_facts`、`_baseline_part`、`_baseline_key`，用现有 schema/节点提取器。按提交、路径和 reader 语境复用，勿为每个 site 建完整 checkout/map 或存新永久账本 |
| Git 命令和原始失败文本 | `map/common.py` 的 `git_run`、`MapError`、`git_path_object`、`git_blob_batches`，`map/records.py::_shallow_boundaries` 已按 Git 元数据判断真正浅边界。archive 的 first-addition 只管不可变原话，不适合作为 known 字段内容的更新时间 |
| 现有用户出口 | `cli._brief`、`brief_layout` 和 `run_report._known_brief` 替换/补充 K 文案，`cli.show_catalog` 显示 known 编号的详情，`--all` 复用现有静态图。审查走 `cli._show_review` 专门路由短路 |
| 既有行为对照 | `test_known_add.py`、`test_catalog.py`、`test_session_brief.py`、`test_standing_backlog.py`、`test_writer_reviews.py` |

## 实测与验收

1. 真正 span 覆盖 TOML 头、值和有意义的多行内容，不吃下条记录及分隔空行。解析合法性继续由 `tomllib` 判定。微型探针确认当前 `_HEADER` 行扫描会把三引号内伪表头当真正位置（beta 被归到第 7 行，真实表头第 13 行），带转义引号键和内联表仍被合法读取却是 line 0。对引号、转义、数组、注释、BOM/CRLF 和文本中的伪表头测试同一行为。合法但无法定位的少数形态保持正常读取，年龄只能给未知。别让为了定位而引入的语法假设变成新的输入错误。
2. `git_spans_probe.py` 的 C1 新建记录，C2 只改函数，C3 只改多行 `why` 的内部一行，且 C3 的时间戳早于 C2。真实 blame 把 C3 归到第 8 行，表头仍归 C1。不能按表头或 author/commit time 的最大值选版本。用提交拓扑或比较各候选提交记录的解码语义，明确一个完整的可比较记录版本。合并两条不可比较的归因链时，不能任意选一行当完整版本。版本内记录和代码同一次提交时应显示可比的同版本对照，这是方案记载的能力边界。
3. C4 只交换两条完整记录。实测默认 blame 有 6 行归到 C4，`-M1` 仍有 1 行（分隔空行）归到 C4。因此先识别真正 span，再凭语义内容控制移动、纯排版或无关条目的刷新。已归责内容缓存可以复用 blob/record/span，但 blame 归属依赖仓库、路径、提交、替换 ref 和浅边界。相同 blob 在不同历史或 deepen 后不能共用“历史到此”的结果。工作区未提交值不要用 HEAD 的旧 span 作“已记录同意”，全零归因也不算 Git 提交。
4. 深度 2 合成副本通过本地 `file://` 克隆，HEAD=C6，浅边界 C5。Git 默认同时标出完整仓库真实根（全部 17 行且历史完整）和浅仓库的 C5。加 `--root` 后两种 boundary 都消失。应按实际浅边界判定，而非见 boundary 就不可查或因为 clone 是 shallow 就丢一切证据。深度 1 的边界应显示短 SHA 和方案的 `not pinned (history ends at …)` 语义。完整根可建立同版本证据。浅边界上方新加的完整记录仍可按现有 Git 数据判断。先检查真实边界是否碰到被选中的记录版本。deepen 后复测应无遗留未知结果。
5. 真 Git 命令错误对照为 `git blame --line-porcelain HEAD -- missing.toml`，实测 128，`fatal: no such path missing.toml in HEAD`。测试可用一个 Git 调用的隔离注入保留原 stderr，并跑 `show` 和 `--all` 双出口。缺失树对象／错误历史不是正常“文件不存在”或“未变化”。本来合法的 active known 条目也不要因此退出红灯。
6. C5 用 `git mv logic.py moved.py`，实测 Git diff R100，blame 的原路径为 logic.py。换文件位置后同 Python 节点的 `fp` 保持。合成验证仅看同名且一项匹配的可证路径，未更新旧指针时保留现有 invalid-known verdict 和现有 move hint。再测改指针恢复、同文件内函数换行、函数重命名、删除、同名歧义、有编辑的移动。代码失去原位置与旧值不可证分开表达，不能用全仓唯一同名猜测或把旧位置缺失当 fresh。
7. 微型 extract 的结果 `fingerprint-output.json` 确认仅注释两项 node fp 不变，改函数内字面量仅函数 fp 改，改模块常量仅常量 fp 改。U15a 后续验证含 function/method/class/constant、整文件排序的 qual/fp、Prisma/SQL 对应边界。以独立语义事实取指纹，不哈希带位置字段的 schema 原始字典。若支持文档型 known site，复用现有文档内容意义并分清与已取消的 doc-marker ageing 版本；未能建立当前／历史两端等价时说不可比。一个 entry 的多个 site 不能把部分未知压成全部 fresh。
8. U6a row 2 计数而非计时。批量 blame 一张 known 表，Git 读取按唯一历史版本和路径合并，缓存只为可重建证据。没有适用 known 时不做历史查询或多开 map。K 栏挤满也保留现有总行数和截断语义。对 `asked` 之类行政字段，若未改变问题本身，不将其包装成主人已核对代码的证明。
