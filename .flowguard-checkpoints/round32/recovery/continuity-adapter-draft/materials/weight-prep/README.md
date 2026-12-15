# 第 32 轮公开命令与保存写法复核草稿

**供复核，尚未判分。** 参照是 `1978ef770b86001ab427941ea8888c304fefbe3d`，候选是 `a3af5be6c0b4c46c1a6f3fe2f2c3139ca9ac7550`。文件名的 80 指计划中的版本，不代表已经发布。这里使用 `audit/authcheck/old-src` 和 `audit/authcheck/next-src`，不读正在编辑的产品工作区。

采用第 32 轮 `PLAN-rev3.md` 的 P9 和修订 3.7。GW8 的上限为 8 个命令、6 个分操作、19 个选项。GW10 为 58 种可维护的保存输入。原始计数清单和原始比较程序仍待找回。两张参照表来自 `proof/weight` 内的重建稿，语义分类沿用同目录的 `cli-forms-review.md`。下表列出 `proof/gate-preflight/dynamic-preflight.py` 第 228–268、340–355 行所区分的口径。该程序没有在这里运行。

## 如何复核

- `cli_80.draft.json` 逐项列出参数的作用范围、源码行、手动解析、历史接受项、被拒绝的旧写法和独立适配器。源码行均在 `flowguard/intent/cli.py`。
- `forms_80.draft.json` 保留每个参照条目的标识、语法、归属、测试线索。现已拒绝的旧输入移入不计数清单，保留处理建议。测试文件名是复查线索，没有作为测试成功的凭据。
- `diff.draft.json` 列出两版计数、跨组移动、新项、同组改写、抽取的字段和公开文件摘要。按条目的 `owner` 文件配合 `owner_definition_lines` 对照定义。行号只对应这两份快照。
- `inventory.py` 只读文本、TOML 和 Python 语法树，逐表复原 7.0 的命令并与旧草稿比对。保存写法依靠人工映射，程序核验声明、字段、退役参数、来源定义和所指测试文件。它不会从函数名自动证明一个语法分支能运行，也无法自动发现所有未列入草稿的写法。
- `controls.py` 用合成源码和内存清单测试计数器。不会导入产品。运行目录为含 `env.sh` 的工作根目录。复跑时另用未占用的回执编号。

```bash
source env.sh
python -B -I tools/reap-processes.py --receipt audit/weight-prep/04-controls.receipt -- python -I -B audit/weight-prep/controls.py
python -B -I tools/reap-processes.py --receipt audit/weight-prep/05-recompute.receipt -- python -I -B audit/weight-prep/inventory.py
```

首次生成用同样命令，在 `inventory.py` 后加 `--write`。该选项只输出本目录三份草稿。默认模式重新计算并逐字节核对三份文件。已留存 01 生成、02 合成检查、03 复算三份回执，均正常退出。七项合成检查覆盖作用范围、同名选项、新增选项、未知解析路径、重复归类、跨组移动和缺失依据。

## GW8 的数值为什么不同

| 计数 | 7.0 | 候选 |
|---|---:|---:|
| 顶层命令 | 8 | 8 |
| 命令内分操作 | 6 | 6 |
| 参数表可见选项，按拼写 | 19 | 18 |
| 参数表可见选项，按作用范围 | 20 | 19 |
| 公开选项含手工解析的 `--root`，按拼写 | 20 | 19 |
| 公开选项含 `--root`，按作用范围 | 21 | 20 |
| 再加隐藏但接受的兼容项，按拼写 | 21 | 20 |
| 再加隐藏但接受的兼容项，按作用范围 | 22 | 21 |

旧复核说明建议使用 `public-distinct`。两个入口共用解析器，空命令显示简报，内建帮助单列。手工解析的 `--root` 仍公开。只有 `--id` 同时属于 `known add` 和 `req add`。隐藏的 `req add --kind request` 兼容旧输入，`glossary` 和 `adoption` 只给退役提示。历史存档中这两个类型仍可读。

候选第 5286–5287 行的 `check --deep` 改为只给迁移提示，指向 `check --all`。第 5297、5340–5344、5368–5371 行新增 `new-task -`，其中 `-` 是可选位置参数，仅从标准输入读取本次任务。故位置参数声明从四处增至五处，选项数不增加。单独的 pytest 插件仍登记了 `--flowguard-deep`，但 `plugin.py` 第 2191、2283 行隐藏并拒绝它。Vitest 的私有操作及参数拼写无变化。独立适配器的登记项不计入主命令。

## GW10 的增减

| 旧稿语义分类 | 7.0 | 候选 |
|---|---:|---:|
| 项目设置 | 11 | 10 |
| 源码注释 | 7 | 9 |
| 文档标记 | 5 | 6 |
| Python 声明与值 | 8 | 7 |
| 引用来源 | 7 | 7 |
| 规则与已知事项 | 6 | 6 |
| 账本 | 2 | 2 |
| 存档命令 | 5 | 5 |
| 独立写法合计 | 51 | 52 |
| 另记的可选控制 | 24 | 20 |
| 两者合计 | 75 | 72 |
| 单列的不计数条目 | 11 | 19 |

### 项目设置

`structure/store.py` 第 367–371 行列出当前类型和历史类型。`intent/config.py` 第 76–105 行校验项目设置。嵌套账本按两个可写键计，不再加算容器。

| 候选设置 | 实际用途与复核位置，均相对 flowguard |
|---|---|
| `roots`、`exclude`、`authority_docs`、`skip_policy` | 搜索根、排除路径、授权文档和跳过策略仍由 `intent/config.py:load_config` 读取 |
| `intent` | 自定义声明目录，`intent/config.py:141–142` |
| `screen_lines` | 限制查询结果篇幅，`intent/cli.py:2407–2408` |
| `propagate` | 识别会继续传递异常的 JS 或 TS 函数，`structure/readers/context.py:19–34` 和 `ecma.py:614` |
| `archives` | 标识归档文件，`structure/api.py:1343`、`intent/ledger.py:441` |
| `ledger.paths`、`ledger.exclude` | 约束账本所查路径，`intent/ledger.py:202–208` |
| `check_lines` | 7.0 接受但无报告用途。候选在 `structure/store.py:438–449` 仍能读取历史设置，当前配置拒绝该键，提示删除并使用 `show --last --full` |

### 新写法和已删写法

- `intent/sources.py:384–387,570–583` 只增加 `every_task = true`。它改变一条现有规则的用途，与旧稿中的可选控制同组。省略时沿用原义，写成 false 会报错。共享说明中的生成区单列为生成物。规则对象内部的 `sites` 由注释汇总，不能据此新增规则表键。已知事项的 `sites` 仍有效。没有新增已知事项的 `pin`、账本的 `tests` 或文档固定版本键。
- `flowguard: rule ID` 有两种独立用途。生产函数产生受约束位置，普通测试只提供名称。两者分别计一项，沿用旧稿按函数与字面量分列同名注释的做法。Python 和 JS/TS 的拼写各归同一个用途。见 `intent/anchor_syntax.py:700,729`、`structure/readers/ecma.py:553`、`intent/sources.py:1940–1978`，以及 `test_rule_pointers.py`。名称不能证明执行或通过。旧有的 `calibrated_by=` 改进了解析，未另增一种控制。
- `intent/docs.py:530,622–771` 增加首行 `<!-- flowguard: reference -->`。只算一种显式标记。其后可识别列名、范围、枚举、删除行为、路径、已删除名称六类资料。它们属于一般文档里的检查内容，没有六种新的显式指令。例见 `test_reference_docs.py:65–82`。
- `intent/api.py:35–80,155–164,237–247` 移除 `states()` 和规则的 `overrides`、`supersedes`、`total`、`uses`、`confirmed`。旧位置参数也有拒绝分支。源码的 `states` 注释仍在 `intent/anchor_syntax.py:806` 附近，存档的 `--supersedes` 仍在 `intent/cli.py:5322`。`equivalent=` 仍校验和保留，不能根据深度检查的移除把它减掉。
- 旧稿并未把直接的静态路径调用、已退役的测试辅助模块、各个语言后缀分别算成可维护输入。故不从总数扣除。迁移仍要核对 `intent/api.py:54–59`、`intent/flow.py:778`、`testing.py:3` 和 `structure/readers/registry.py:16–23`。后者移除了九个扩展名，旧材料的拒绝提示另查 `intent/anchor_syntax.py:236`。常规 `check --static` 仍在。
- 旧稿永久保留的原话、选项、凭据以及账本历史别名按原类别处理。现有存档的类型与字段见差异文件 `archive`。字段名称相同不足以证明所有历史材料能按旧语义使用。

## 仍待独立复核

1. 先定口径，再在冻结版上比较。按作用范围重复计数与按拼写计数会给出不同数量。把相同的规则注释合成一项会比本稿少一项，把 `every_task` 从可选控制移入独立写法会多一项。若把六类参考内容逐一另计，还需说明如何同样处理旧标记内的普通内容。不能看到上限后再改分类。
2. 核对未列入旧稿的手工解析、别名、插件入口、既有可写值和 SDK 实际接受的历史写法。命令的错误码、拒绝时机、产物和语义兼容性需要另行实测。这次没有执行产品或项目测试。
3. 脚本检查这两份公开检出的 HEAD 和所读文件摘要，不能证明整个检出干净。更换候选提交时重新审查差异、锁定来源并重新生成。正式比对还需要独立的完整性审核、一致的声明和对应提交的执行凭据。当前所有候选草稿均保留 `reviewed_complete=false`。
