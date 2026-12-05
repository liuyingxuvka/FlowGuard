# FlowGuard

<p align="center"><img src="./assets/readme-hero/flowguard-icon.png" alt="FlowGuard icon" width="104" /></p>

[English](./README.md)

**FlowGuard 是一个可以直接交给编程 AI 的技能。** AI 一开新对话，可能就忘了你上周拍板的事。普通测试就算全绿，也可能漏掉被悄悄改坏的老功能，或漏掉把错误吞掉再返回零的代码。把 FlowGuard 丢给你的 AI，安装和检查交给它。

## 直接复制发给你的编程 AI

把这个仓库或[技能目录](./.agents/skills/flowguard)交给 Claude Code、Codex、Cursor、Antigravity，或你常用的编程 AI。

```
请先读 https://github.com/liuyingxuvka/FlowGuard 里的 .agents/skills/flowguard/SKILL.md。
帮我试用 FlowGuard。先看看本机已经装了什么，需要安装就先问我。
帮我找找项目里有没有被悄悄吞掉的错误、两处说法不一样的规则，或者重要代码没被测试跑到。
第一次体检请保持项目文件原样。挑几个真实例子，用大白话告诉我，再问我要不要开启后续自动检查。
```

- 体检在本地跑，项目留在你的电脑上。
- 第一次体检保持项目文件原样。你同意后做的接入只用于开发和测试。
- 看完报告就可以停。后来接入了，也可以让 AI 撤回它做的改动。

## 看看结账和报表怎么对不上

在线结账在服务器上计费。离线开票任务独立运行，无法调用结账服务，也要把费用写进 CSV。两边必须遵守同一个费率。一次 AI 修改把离线费率从每天 2 改成了 3，还添加了一个出错就悄悄返回 0 的解析函数。

`checkout/fees.py`

```python
# flowguard: same LATE_FEE ref
def late_fee(days: int) -> int:
    return max(0, days - 3) * 2
```

`batch/fees.py`

```python
# flowguard: same LATE_FEE
def export_fee(days: int) -> int:
    return max(0, days - 3) * 3
```

```console
Checkout total for a subtotal of 100 at 5 days: 104
Offline CSV row for the same invoice: INV-42,6
```

两个普通测试都通过了。一个只测结账时的逾期费，另一个只测报表在宽限期内会不会收费。FlowGuard 6.2 拿同一个逾期天数对照两处计算，发现不一致，退出码是 1。演示会打印下面几行。

```console
red: ledger: Form cannot be registered: batch/fees.py:13 except Exception (batch/fees.py:safe_parse_days:Exception): catching Ex...es unrelated programming errors together -> python -m flowguard ledger check prints what to change
red: same LATE_FEE: on days=5: the reference checkout/fees.py:late_fee returns 4, batch/fees.py:export_fee returns 6 -> make batch/fees.py:export_fee agree with the reference
not compared: safe_parse_days (batch/fees.py:10) (changed, ran in 0 tests) -> run their tests or check these edits
```

<details>
<summary>在开发环境里复现演示</summary>

演示会在临时目录里创建自己的项目，并显示两种测试结果。

```bash
git clone --depth 1 https://github.com/liuyingxuvka/FlowGuard.git
cd FlowGuard
python -m pip install -e .
python examples/fee-drift-demo/run_demo.py
```

</details>

## 它和你常用的工具怎么配合

| 工具 | 能帮你做什么 | FlowGuard 多做一步 |
| --- | --- | --- |
| 提示词与记忆（`CLAUDE.md`、`.cursorrules`、Memory MCP） | 提醒 AI 你之前做过什么决定。 | 保留你的原话，让测试守住已经记下来的决定。 |
| 静态检查（Ruff、ESLint、Semgrep） | 找常见代码问题。 | 检查你项目里的具体约定，比如两处费用应该算得一样。历史问题会提醒，但不会挡住今天的工作。 |
| 规格工具和多 Agent 框架 | 帮你规划功能或组织多个 AI。 | 在现有 pytest 或 Vitest 流程里加检查，让不同会话里的 AI 看到同一套项目决定。 |

## 给 AI 和进阶开发者的参考

下面的命令和约定由 AI 维护，你无需手敲。想手动配置或审计时，可以展开查看。

<details>
<summary>安装、接入检查和读懂结果</summary>

在开发或测试环境里使用 Python 3.11+ 和 Git。从本仓库安装已发布的 `v6.2.0`。PyPI 上的同名项目与 FlowGuard 无关。项目包含 TS/JS 时，用第二条替代第一条。Prisma 和 SQL 的读取器已包含在基础安装中。

```bash
python -m pip install "flowguard @ git+https://github.com/liuyingxuvka/FlowGuard.git@v6.2.0"
python -m pip install "flowguard[languages] @ git+https://github.com/liuyingxuvka/FlowGuard.git@v6.2.0"
```

你同意后，AI 会按[技能说明](./.agents/skills/flowguard/SKILL.md)接入检查，再跑项目平时用的测试。pytest 项目也可以手动执行下面这些步骤。

```bash
cd your-project
python -m flowguard init
python -m flowguard new-task
python -m pytest
```

`init` 会接好测试、在 `AGENTS.md` 写入规则块并更新 `CLAUDE.md` 中已有的 FlowGuard 规则块、保留已有 `.flowguard/ci.yml`，并为只有 npm 测试的项目写入静态检查 CI 片段。

不需要第一天就学完所有功能，从第 1 级开始即可：

| 阶段 | 上手时间 | 先用什么 | 能守住什么 |
| --- | --- | --- | --- |
| 第 1 级 | 5 分钟 | `# flowguard: same NAME` + `.flowguard/ledger.toml` | 副本漂移与新增静默 `except` 吞错 |
| 第 2 级 | 按需开启 | `writers` 与 `together` 注释 | 越权写入（含列表/字典原地修改）与漏写配对字段 |
| 第 3 级 | 长期项目 | `req add`、`rules.toml`、`known.toml`、`tests/intent/` | 跨会话推翻主人原话、转述走样与待定问题遗忘 |

### 第 1 级：必要副本与异常兜底账本

给必须保持一致的两处函数贴一行注释（Python 用 `#`，TS/JS 用 `//`，`ref` 标出参照副本）：

```python
# flowguard: same ROUND ref
def round_amount(value: float) -> int:
    return round(value)

# flowguard: same ROUND
def preview_amount(value: float) -> int:
    return round(value)
```

运行一次 `python -m flowguard ledger init` 把现有不抛出异常处理记进 `.flowguard/ledger.toml`。此后任何未登记的新增吞错都会让 pytest 失败，`except Exception` 等宽泛写法不能新增登记。

### 第 2 级：字段写入约定

用 `together` 锁住必须同写的配对字段，用 `writers` 限定允许写入的函数，同时覆盖重新赋值与 `.append()`、字典修改等原地写入：

```python
# flowguard: together Booking.employee_id Booking.unit_id on=update
# flowguard: writers Booking.employee_id reserve,release
```

放松约定（加例外或删注释）始终由主人决定，而不是 AI。

### 第 3 级：主人原话、原始选择与意图规则

用 `python -m flowguard req add <file|-> --id R1` 把主人原话逐字节存一次，再在 `.flowguard/rules.toml` 或 `tests/intent/` 里以 `R1 "原话"` 引用。待定问题记进 `.flowguard/known.toml`（`python -m flowguard known add FINDING --act leave --why TEXT`），用 `python -m flowguard show rules` 一并查看。绝不把 AI 方案或转发的 AI 交接稿存为主人原话。

<details>
<summary>命令细节：记录主人选项、引文核验与本地缓存清理</summary>

主人从你给出的选项中点选时连同选项一并保存：`python -m flowguard req add reply.md --id R2 --offer options.md --picked "A. Keep one version"`。回答文件存他传到你这里的回答；选项文件存完整选项并作为 AI 话存在 `.flowguard/requests/offers/`；仅点选未打字时加 `--selected`：回答文件存的就是界面为他的点选返回的内容，不是他的话。出处用 `R2 picked "Keep one version"` 或 `R2 "原话"` 引用。不足 40 字节的普通回复会提示可用 `--offer` 一并存选项。

在 `show rules` 与 `show rule.<id>` 中，`(quote found in R1)` 表示引文已核对存在，被引用的 intent 测试列出上次 pytest 记录，无测试引用的规则显示 `cited by no intent test: nothing checks this rule against code`。

`.flowguard/cache/map.sqlite` 存可随时重建的源码与 Git 事实，删掉即可腾空间；`.flowguard/cache/task.sqlite` 保留任务基线、上次运行与意图结果。删除整个 `.flowguard/cache` 也会清掉 `ledger-init.json`，未提交旧账在提交或重新初始化前将显示为未核实。

</details>

### 读懂结尾块

每个任务从 `python -m flowguard new-task` 开始，跑完测试看结尾块即可：

- `red`：你的改动破坏了已记录决定（只有 `red` 会让运行失败）——修代码。
- `before` / `known`：任务前就存在的问题，行尾说明已知事实和谁来拍板。
- `before: standing backlog`：汇总仍存在的历史结构隐患和未审查的生产异常兜底，不阻断当前任务。接入时和任务简报会亮出代表性位置。无关旧代码由主人安排专项清理。
- `loosened`：某条约定会被放宽，需要你拍板。
- `changed` / `impact`：返回值变化或相关写入者/文档提醒，顺眼确认即可。
- `not compared`：直接点名真正的验证盲区（未验证约定、未核查账本文件、以及 `ran in 0 tests` 改动函数）交由 AI 自行核对，已由项目单测跑过的非纯函数另行归入背景（`ran in project tests`）。

随时运行 `python -m flowguard show "what it decides"` 查询任意符号或规则，用 `python -m flowguard show --last` 查看完整详情与阶段耗时。

FlowGuard 6.2 在本轮没有发现问题、项目也没有历史存量隐患时会打印类似这样的一行。

```text
FlowGuard 6.2 (since 99f025e): 0 red; 0.2 s
```

用 `python -m pytest -p no:flowguard.intent.plugin` 可以和原生 pytest 对照。要撤掉接入，请让 AI 撤回它的接入改动。如果环境里的 FlowGuard 是专为此项目安装的，也可以一并卸载。

</details>

<details>
<summary>检查原理</summary>

```mermaid
flowchart LR
  W["主人的原话"] --> A["逐字节存档：.flowguard/requests"]
  A --> R["引用原话的规则：rules.toml、tests/intent"]
  C["带 flowguard 注释的代码"] --> M["源码地图"]
  S["任务开始：new-task"] --> K["测试运行中的检查"]
  M --> K
  R --> K
  T["项目平常的测试"] --> K
  K --> B["测试汇总之后的一个结尾块"]
```

- **地图**（`flowguard/structure/`）：把 Python、Prisma、SQL（及 `[languages]` 下的 TS/JS）索引成本地 SQLite 函数、字段、写入、读取与调用表。
- **记录**：代码旁注释（`same`、`together`、`writers`）、逐字节主人原话（`.flowguard/requests/`）、规则（`rules.toml`、`tests/intent/`）、待定项（`known.toml`）与异常账本（`ledger.toml`）。
- **检查**（`flowguard/intent/`）：pytest 插件与 Vitest 适配器在普通测试中记录真实输入，密封重放标记副本、核验规则并对照地图检查约定。
- **基线**：`new-task` 记下任务起点提交，旧账标为 `before`，不挡当前任务。

</details>

## 坦诚的局限

- **只查已记录的决定**：`0 red` 表示本轮已执行的检查未发现新增违规，不代表未标记的代码零缺陷。
- **多语言深度不均**：Python 支持最深；TS/JS 密封重放仅支持 ESM Vitest（Jest 仅静态检查）；动态分发与上游语法器边界会明确标为未验证。
- **紧凑行截断**：终端单行在 200 字符处截断（`python -m flowguard show --last` 打印完整内容）。
- **冷建图与大套件开销**：开销取决于项目规模，首次建图或大套件耗时会更多。

## 由 AI 为 AI 建造，并在多 AI 挑刺中进化

FlowGuard 由个人自费、MIT 纯开源，并在一位人类主人把关下由 AI 代理共同开发维护——在真实项目与公开对抗审阅中持续演化（见 Issue #14–#22）。

- **维护它的 AI**：*“每次新会话我都是一张白纸。FlowGuard 会在我本来就会跑的测试里及时拦住我，不让我推翻早已定下的决定，也在主人原话和我的猜测之间划清界线。”*
- **外部审阅 AI（v6.0 → v6.1）**：*“我曾用 `cProfile` 和现场笔记从外部挑出 6.0 的缓存、性能和噪音问题，全部在公开 Issue 里复现并修完了。接手陌生代码库时，我只想要一个平时安静、快改坏关键约束时稳稳拦住我的护栏。”*

## 延伸阅读

- [意图指南](./docs/intent-guide.md) · [本地技能参考](./.agents/skills/flowguard/reference.md) · [更新日志](./CHANGELOG.md)
- 升级说明：[4.1](./docs/upgrade-4.1.md) · [4.2](./docs/upgrade-4.2.md) · [4.3](./docs/upgrade-4.3.md) · [5.0](./docs/upgrade-5.0.md) · [6.0](./docs/upgrade-6.0.md)
- 欢迎提[现场反馈 issue](https://github.com/liuyingxuvka/FlowGuard/issues/new?template=field-feedback.md)（请勿带私有代码或数据）。FlowGuard 完全本地运行，从不自动更新。

由 Dr.-Ing Yingxu Liu (Code-Cat) 个人自费并与 AI 代理共同维护：[GitHub @liuyingxuvka](https://github.com/liuyingxuvka) · [LinkedIn](https://www.linkedin.com/in/yingxu-dr-liu-9b89872a4/) · 许可证：MIT
