# U12b 接入与写入边界

核对基点 `0473f1da`。实测只在外部临时目录用合成 Git 项目，未动产品或真实项目。U12a 负责渲染、标记解析和大小提示，本笔记只负责写入。

## 按修订执行

- PLAN-rev3 §2.3、§3、§4 保留根目录普通 `CLAUDE.md` 中既有 FlowGuard 旧规则块的刷新。新版 owner 区只写入根目录 `AGENTS.md`。普通无块 `CLAUDE.md` 即使没有 `@AGENTS.md` 也不追加任何内容，根目录和 `.claude/` 都不创建文件。只有实际会更新的既有根规则块出现在预览。
- PLAN §U12b 的 G1 新增规则／owner 两区、G1 预览与 `test_claude_md_g1_gets_both_regions_and_preview_lists_it` 被上述修订替代。PLAN-revisions A25 的 Git mode 120000 和跨平台 BOM/CRLF、B6 的用户级和团队级文件保护仍适用。B8 的事前告知适用于保留的根规则块刷新。U13b 的范围由 X1 与 P6 决定。
- `.claude/CLAUDE.md`、`GEMINI.md`、`CLAUDE.local.md`、`AGENTS.override.md`、`.github/copilot-instructions.md`、`.github/instructions/*`、祖先和用户级文件均不加 owner 区。旧 U12b 的 “whatever markers they hold” 涵盖受保护文件，故保留其存在或漂移的读取行为，用专门写入保护测试卡住。实测旧 `docs` 会改写这些路径的通用 `generate` 区，收紧时继续保留普通项目 Markdown 的通用区域能力（rev3 §2.5）。
- Revision 3.7 已固定 U1b 使用代码位置的 `flowguard: rule ID`，原 U12b 提示中的 TOML `sites` 过时。当前可提示仅项目中每项工作都必须遵守的规则设 `every_task = true`，然后 `python -m flowguard docs`。P2 的最小函数指针等 U1b 接入之后再展示。继续使用 U3b 的同一记录路径，避免另起日报行。
- Revision 3.2 P9 的 GW4 是常规初始化写入白名单，根 CLAUDE 既有块刷新按 §2.3 作为明确例外。GW2b 的仓库自身 owner 区上限是 1,045 B／7 行，不把它用于用户项目的 4 KiB 提示。

## 实测基线

命令由外部 `write_probe.py` 运行，导入该 pin 的归档代码，输出 `probe-output.json`。额外两类兼容边界见 `supplementary-output.json`。Linux 实测退出码如下。

| 夹具 | 当前行为 |
| --- | --- |
| 根 `AGENTS.md`／旧块 `CLAUDE.md` 软链到根外 | `show AGENTS.md` 各 0，文件未变，输出列出外部绝对路径。 `init` 各 0，链接仍在，外部目标写变 |
| Windows 等价替身，Git mode 120000＋物理常规文件 | `init` 两种均 0，AGENTS/CLAUDE 替身都写变 |
| 仓库内和仓库外的普通文档软链 | `docs` 0，外部目标保留，仓库内非 Markdown 目标经别名写变 |
| 无块普通根 CLAUDE／有旧块普通根 CLAUDE | 预览及初始化均 0，分别不列出且不改／列出并刷新 |
| AGENTS 的 UTF-8 BOM/CRLF 与普通文档的 UTF-16LE BOM/CRLF | 两命令均 0，改了目标区，BOM、换行、前后正文保留 |
| 混合换行普通生成区 | `docs` 0，手写区原有 LF 被统一成 CRLF，首尾字节均未保留 |
| 受保护 vendor 文档带普通 `generate functions` 区 | `docs` 0，7 种探针全部写变，包含 copilot、个人覆盖和嵌套 CLAUDE |

## 最小落点与验收

1. `intent/cli.py` 的 `init` 在目录创建和多项写入后才读 AGENTS。先走 U12a 区域验证再开始任何写入。 `_show_init_preview` 当前在委托预览版 `init` 之前读取目标，须共用路径及区域预检。 `write_docs` 应在构图前识别损坏的 owner 区，避免改变缓存或其他文档。试验重复、未闭合和代码围栏内伪标记，列出项目相对 `file:line`，检查所有原始字节、Git 状态与已存在缓存均保持。完整的 region 由 U12a 解析，U12b 不另起一套。
2. `intent/docs.py` 的 `documents` 已阻挡解析到根外的链接，但容许指回根内。写入时共享实体保护，拒绝写入实体链接或 Git 记录 mode 120000 的文档，检查父路径含链接或 Windows junction。Git 已有 `git_run` 可读 `ls-files --stage -z`，当前 `git_path_object` 返回 OID，不能辨识 120000。预览用词法相对路径表达，勿用会 resolve 的 `cfg.rel` 报拒绝路径。现有根 CLAUDE `_rules_rewritten` 中 H1/H2 迁移及规则块内更新保留，挂在同一保护和批准清单上。
3. 把 `test_claude_md_g1_gets_both_regions_and_preview_lists_it` 换成普通旧块刷新、预览只列实际会写的文件、有无 `@AGENTS.md` 的无块文件均保持、从未创建根／嵌套文件。合成的 copilot 负例同时带 owner 标记和普通 generate 标记，其他普通项目 Markdown 同 fixture 保留可更新对照。外部文件用兄弟目录合成链目标，断言目标字节、链接、外部不存在文件全不变。预览不列外部绝对路径。对初始化的配置、sentinel、CI 路径保留现有正常预览与写入验收。
4. 全平台软链回归使用 `git config core.symlinks false`，物理文件置入有旧块的文本，`git hash-object -w --stdin` 准备模拟目标，再 `git update-index --add --cacheinfo 120000,<oid>,<path>`。分别断言 `ls-files --stage` 的 mode 和磁盘 regular file，然后实际跑预览和写命令，字节不变。Linux 同跑实体软链。Windows 需要目录转向时可复用 `tests/test_public_docs.py` 已有的 `cmd /c mklink /J` 探针，检查 junction 的 reparse tag 与根约束。无需要求 Windows 的符号链接特权即可命中核心回归。
5. 首次把 owner 区插在根 AGENTS 规则块之前，挪位置后原地更新，`every_task` 空集合不自建标记。使用 `read_bytes`／`write_bytes` 证实 UTF-8 BOM、CRLF、UTF-16LE 正例及混合换行案例的手写前后完全逐字节保留。U12a 的标记范围正好提供字节切片边界，勿把后续生成结果通过全文件换行重组。第二次执行可用输出字节不变验收。
6. `intent/sources.py` 的现有 catalog/signal 路径比较 `every_task` 的空/false 与 true。加入用 recorded 明细 `rule.X now applies to every task`，撤出用 `loosened: rule.X no longer applies to every task`。同时改来源或规则文字时仍能看到 scope 事实，检查 sink 的重复键处理与 U3b 单行摘要。请求命令的两条继续录规则路径使用同一 hint；报告计数仍来自现有 owner。
7. 建议用 `tests/intent_engine/test_init_rules_block.py`、`test_installation_preview.py`、`test_docs.py`、`test_loosened.py` 对应 owner 验收，再按既定单位计划跑全仓检查。这里未跑任何仓库套件。
8. 代码落完后复用 U6a row 4 计数检查。 `check --static` 和 `new-task` 的文件读取数不得高于同夹具 7.0 的实测常量，只有存在 every-task 规则或 owner 标记时可加 6。路径写入检查留在写入和预览入口，普通日常读取不必反复调用 Git。
