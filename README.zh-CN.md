# FlowGuard

<p align="center">
  <img src="./assets/readme-hero/flowguard-icon.png" alt="FlowGuard icon" width="96" />
</p>

<p align="center">
  <strong>把项目体检交给你的编程 AI。</strong><br />
  一项免费的 AI 技能，帮你排查隐藏风险，守住已经写下的约定。<br />
  <sub>本地检查 · MIT 开源</sub>
</p>

<p align="center">

[English](./README.md)

</p>

AI 改了一处规则却漏了另一处，普通测试也可能全绿。把这个技能交给你的 AI，让它检查项目并用大白话汇报。安装和命令由 AI 代劳。

## 把这三行发给你的编程 AI

用能读文件、执行命令的助手，例如 Claude Code、Codex、Cursor 或 Antigravity。也可以直接把[技能目录](./.agents/skills/flowguard)交给它。

```
请先阅读 https://github.com/liuyingxuvka/FlowGuard 里的 .agents/skills/flowguard/SKILL.md，
帮我给当前项目做一次只读的 FlowGuard 体检。需要安装先问我，不要改动我的项目文件，
挑出最值得注意的 2～3 个真实隐患，用大白话告诉我。
```

1. **在临时副本里体检。** FlowGuard 扫描源码，可能在副本里建账本和缓存。AI 会保留原项目文件。
2. **核实线索。** AI 对照源码，讲清最多三处核实过的风险。发现不足三处时，会说明查了什么。
3. **由你决定是否持续检查。** AI 会先列出要改的开发和测试配置，再请你确认。

FlowGuard 的检查在你的开发环境里运行。你使用的 AI 会按所用服务的数据政策读取代码。安装依赖和执行项目自己的测试也可能联网。
没有测试也能查源码。比较运行结果则需要测试提供输入。报告只覆盖实际跑过的检查。

## 普通测试可能漏掉的四类风险

| 风险 | 例子 | FlowGuard 查什么 |
| --- | --- | --- |
| **两处规则算出不同结果** | 在线结账和离线账单导出采用了不同费率 | 测试给出输入、两处都能安全重放时，对照标记过的副本。 |
| **报错被吞掉** | `except Exception: return 0` 把真实错误藏起来 | 建好异常兜底账本后，查能识别却未登记或不允许登记的新增处理器。 |
| **字段写入约定被绕过** | 从捷径改动了关键字段，或没同步更新配对字段 | 检查源码读取器能识别的写入，看它是否遵守已经写下的权限和配对约定。 |
| **已定的决定被改回去** | 新开一个 AI 会话后改掉你上周定下的规则 | 逐字节存下你提供的话。决定写成标记或测试后就能核验。 |

## 可复现示例：普通测试全绿，FlowGuard 查出问题

示例有两处必须使用同一逾期费率的逻辑：在线结账（`checkout/fees.py`）和离线 CSV 导出（`batch/fees.py`）。
演示先给两处标好 `same LATE_FEE`，并运行 `ledger init`。接着把离线费率从 `2` 改为 `3`，加上一处 `except Exception: return 0` 兜底。

**`checkout/fees.py`**（在线结账）：

```python
# flowguard: same LATE_FEE ref
def late_fee(days: int) -> int:
    return max(0, days - 3) * 2
```

**`batch/fees.py`**（独立离线导出任务，被 AI 修改后）：

```python
# flowguard: same LATE_FEE
def export_fee(days: int) -> int:
    return max(0, days - 3) * 3


def invoice_row(invoice: str, days: int) -> str:
    return f"{invoice},{export_fee(days)}"


def safe_parse_days(raw: str) -> int:
    try:
        return int(raw)
    except Exception:
        return 0
```

结果同一笔逾期 5 天的账单，两边算出了**两个完全不同的数字**：

```console
Checkout total for a subtotal of 100 at 5 days: 104
Offline CSV row for the same invoice: INV-42,6
```

**两个普通测试都通过**（`2 passed`，退出码 `0`）。一个测在线结账第 5 天，另一个测离线导出第 3 天，仍在宽限期内。
开启 FlowGuard 后仍跑这两个测试，命令退出码变为 `1`。报告指出费率不一致和异常捕获过宽。

```console
red: ledger: Form cannot be registered: batch/fees.py:13 except Exception (batch/fees.py:safe_parse_days:Exception): catching Exception hides unrelated programming errors together -> python -m flowguard ledger check prints what to change
red: same LATE_FEE: on days=5: the reference checkout/fees.py:late_fee returns 4, batch/fees.py:export_fee returns 6 -> make batch/fees.py:export_fee agree with the reference
```

演示最后用 `show --last` 显示这次测试保存的记录。

> **AI 可以这样用大白话汇报**
> *“这两个测试都通过了。同一笔逾期 5 天的账单，结账加 4，CSV 导出却加 6。新加的函数会把错误当成数字 0。”*

<details>
<summary>想在本地亲自复现这个对比？（只建临时目录，不碰你的项目）</summary>

演示脚本会在临时目录里新建一个一次性 Git 仓库，把原生 `pytest` 和 FlowGuard 的运行结果并排打印出来。

```bash
git clone --depth 1 https://github.com/liuyingxuvka/FlowGuard.git
cd FlowGuard
python -m pip install -e .
python examples/fee-drift-demo/run_demo.py
```

</details>

## 它和你已经在用的工具怎么配合

| 工具类型 | 它擅长做什么 | FlowGuard 补上的那一块 |
| --- | --- | --- |
| **提示词与记忆**（`CLAUDE.md`、`.cursorrules`、Memory MCP） | 提醒 AI 先前的决定和上下文。 | 逐字节留住原话，运行时检查已经写成标记或测试的约定。 |
| **静态检查**（Ruff、ESLint、Semgrep） | 查代码写法，包括部分吞错和自定义规则。 | 可以用测试输入比较标记副本，核对可识别的写入是否符合约定，并要求新增兜底写明理由。 |
| **规格工具与多 Agent 框架** | 规划新功能或协调多个 AI。 | 在现有开发和测试配置里加入检查，使用源码注释、配置和记录。 |

## 给 AI 和进阶开发者的参考

下面的命令和约定由 AI 维护，你无需手敲。想手动配置或审计时，可以展开查看。

<details>
<summary>安装、接入检查和读懂结果</summary>

在开发或测试环境里使用 Python 3.11+ 和 Git。从本仓库安装 `v7.0.0`。PyPI 上的同名项目与 FlowGuard 无关。项目包含 TS/JS 时，用第二条替代第一条。Prisma 和 SQL 的读取器已包含在基础安装中。

```bash
python -m pip install "flowguard @ git+https://github.com/liuyingxuvka/FlowGuard.git@v7.0.0"
python -m pip install "flowguard[languages] @ git+https://github.com/liuyingxuvka/FlowGuard.git@v7.0.0"
```

想固定到某个源码提交，请查看[发布说明](https://github.com/liuyingxuvka/FlowGuard/releases/latest)。
如果页面提供了按提交号安装的命令，直接复制即可。如果页面只列出完整提交号，用它替换上面命令里的标签。

启用前，AI 会按[技能说明](./.agents/skills/flowguard/SKILL.md)先给你看会改哪些文件。清单包括开发说明
（`AGENTS.md`、`CLAUDE.md` 中已有的 FlowGuard 规则块）、测试和 CI 配置、需要调整的 npm 测试设置、
兜底账本和本地缓存。如果自定义设置或链接指向项目外，AI 会把实际目标也列出来。具体路径见
[启用写入清单](./.agents/skills/flowguard/reference.md#setup-write-inventory)。你同意后，AI 才启用检查，
把 `git status --short` 和 `git diff` 给你看，再跑项目平时用的测试。以下是从未接入 FlowGuard 的 pytest 项目的操作步骤。

```bash
cd your-project
python -m flowguard init
python -m flowguard ledger init
python -m flowguard new-task
python -m pytest
```

`init` 会接好测试，在 `AGENTS.md` 写入给 AI 的指令，并更新 `CLAUDE.md` 中已有的 FlowGuard 块。
已有 `.flowguard/ci.yml` 会保留。项目用 npm 跑测试而 pytest 没有自己的用例时，可以生成只做静态检查的 CI 片段。
只有账本尚未建立时才运行 `ledger init`，并在下一次修改源码前完成。如果项目没有测试，可以运行 `python -m flowguard check --static` 查源码。运行时行为仍未经测试。

从项目实际需要的检查开始。

| 阶段 | 先用什么 | 能守住什么 |
| --- | --- | --- |
| 第 1 级 | `# flowguard: same NAME` + `.flowguard/ledger.toml` | 已标记的副本和能识别的新增异常兜底 |
| 第 2 级 | `writers` 与 `together` 注释 | 能识别的越权写入或漏写配对字段 |
| 第 3 级 | `req add`、`rules.toml`、`known.toml`、`tests/intent/` | 跨会话保留主人原话、已写进测试的决定和待定问题 |

### 第 1 级：必要副本与异常兜底账本

给必须保持一致的函数加注释。Python 用 `#`，TS/JS 用 `//`，`ref` 标出参照副本。

```python
# flowguard: same ROUND ref
def round_amount(value: float) -> int:
    return round(value)

# flowguard: same ROUND
def preview_amount(value: float) -> int:
    return round(value)
```

`same` 需要测试实际跑到一处副本并提供输入。写日志等副作用可能妨碍安全重放，此时标记过的约定也可能显示为 `not compared`。

`python -m flowguard ledger init` 把已有的不抛出异常处理记进 `.flowguard/ledger.toml`。启用账本后，会核查能识别的新增兜底。
Python 的裸 `except` 和字面写法 `except Exception` 无法登记为新增兜底。Python 的别名写法（例如 `except E`）或 TS/JS 的 `catch` 可以登记，但需要写明理由并引用规则。
FlowGuard 核验登记和所引用的文字，是否批准仍由你决定。

### 第 2 级：字段写入约定

用 `together` 标记必须同写的配对字段，用 `writers` 标记可以写入的函数。
源码地图可以识别直接赋值，以及通过有类型标注的对象做的部分原地修改，如 `.append()` 和字典修改。`setattr`、修改 `__dict__` 等动态写法可能无法纳入守卫。

```python
# flowguard: together Booking.employee_id Booking.unit_id on=update
# flowguard: writers Booking.employee_id reserve,release
```

增加例外或删掉约定注释时，FlowGuard 可能提示 `loosened`。这条提示本身不改变退出码。AI 放松约定前必须得到你同意。

### 第 3 级：主人原话、原始选择与意图规则

用 `python -m flowguard req add <file|-> --id R1` 把主人原话逐字节存一次，再在 `.flowguard/rules.toml` 或 `tests/intent/` 里以 `R1 "原话"` 引用。待定问题记进 `.flowguard/known.toml`（`python -m flowguard known add FINDING --act leave --why TEXT`），用 `python -m flowguard show rules` 一并查看。绝不把 AI 方案或转发的 AI 交接稿存为主人原话。FlowGuard 能保留原字节并核对引用，原话出自谁手由存档的人或 AI 核实。

<details>
<summary>命令细节：记录主人选项、引文核验与本地缓存清理</summary>

主人点选时连同选项一并保存：`python -m flowguard req add reply.md --id R2 --offer options.md --picked "A. Keep one version"`。回答文件存收到的主人答复。完整选项以 AI 的话存入 `.flowguard/requests/offers/`。只点选时加 `--selected`，回答文件存界面返回的点选结果。
出处用 `R2 picked "Keep one version"` 或 `R2 "原话"` 引用。不足 40 字节的普通回复会提示可用 `--offer` 一并存选项。

用 `show rule.<id>` 或 `show rules --full` 查看出处和直接引用规则的测试。
`(quote found in R1)` 表示引文已核对。测试结果过期时需要重跑。
`no direct intent citation found (ordinary tests may still cover it)` 表示没找到直接引用这条规矩的专门测试，普通测试仍可能查到。
用 `show R1 --full` 查看直接替代关系和引用这段原话的条目。

`.flowguard/cache/map.sqlite` 存可重建的源码与 Git 事实，以及 Vitest 重放成功的返回值。返回值可能包含原始测试输入。请勿分享这份缓存，随时可删掉它腾空间。
`.flowguard/cache/task.sqlite` 保留任务基线、上次运行与意图结果。删除整个 `.flowguard/cache` 也会清掉 `ledger-init.json`，未提交旧账在提交或重新初始化前将显示为未核实。

</details>

### 读懂结尾块

每个任务从 `python -m flowguard new-task` 开始，跑完测试看结尾块即可：

- `red` 表示 FlowGuard 发现了会阻断当前运行的问题。修复它点名的内容。普通测试失败也会让运行失败。
- `before` / `known`：任务前就存在的问题，行尾说明已知事实和谁来拍板。
- `before: standing backlog`：汇总仍存在的历史结构隐患和未审查的生产异常兜底，不阻断当前任务。接入时和任务简报会亮出代表性位置。无关旧代码由主人安排专项清理。
- `loosened` 表示本次改动放宽了已记录的约定。这条提示不阻断，接受放宽前需要主人拍板。`recorded` 表示新增了一条项目规则。这两类都要写进给主人的汇报。
- `changed`：有约定的函数（`same` 标记或规则的家）在测试用过的输入上返回了别的值。`impact`：相关写入者、文档或同名副本提醒，顺眼确认即可。
- `not compared`：未验证的约定和未核查的账本文件，交由 AI 自行核对。`not checked in this run`：这次运行没核对的约定，例如改过却没有测试跑到的约定。两者都不让运行失败。

随时运行 `python -m flowguard show "what it decides"` 查询任意符号或规则，用 `python -m flowguard show --last` 查看完整详情与阶段耗时。

这是 FlowGuard 6.3 一次没有问题的小项目结尾块。耗时来自该小项目的示例。

```text
FlowGuard 6.3 (since 99f025e): 0 red; 0.2 s
```

**更新 pytest 接入。** 安装 `v7.0.0` 后，重新运行 `python -m flowguard init`，更新项目现有的 FlowGuard 接入。
更新后，缺少 FlowGuard 或显式禁用时，普通测试仍会运行并照常报告结果。pytest 也会提示 FlowGuard 守卫没有运行。

如果项目仍使用 `v6.2.0` 生成的接入配置，缺少 FlowGuard 可能导致 pytest 在收集测试前就停下来。
在这套旧配置里运行 `python -m pytest -p no:flowguard.intent.plugin`，如果收集到该版的专用接入测试，该测试会失败。项目的普通测试仍可能通过。

要退出接入，请先让 AI 撤回接入改动。如果环境里的 FlowGuard 专为该项目安装，再卸载它。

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
- **检查**（`flowguard/intent/`）：pytest 与 Vitest 可以记录真实输入，在能安全运行时重放标记副本。源码地图和引用规则的 intent 测试看护其它已经写下的约定。
- **基线**：`new-task` 记下任务起点提交，旧账标为 `before`，不挡当前任务。

</details>

## 使用边界

- **对软件的影响。** FlowGuard 在测试运行时守卫。各项测试保留原本的结果，pytest 的 `skip_policy` 可以把跳过或标为预期失败的测试改判为失败。启用工作进程的 pytest-xdist 会在运行测试之前被拒绝。构建、开发服务器和生产环境照常运行。
- **检查范围。** 一份干净的报告只覆盖实际跑过的检查。静态体检能给出未标记位置的风险线索。比较运行结果需要能安全重放的测试输入，重放的输入有数量上限。
- **语言深度。** Python 支持最深。TS/JS 运行时重放使用 ESM Vitest，Jest 项目可做静态检查。解析器和动态语法的限制会留下未验证项。
- **平时守卫与专项体检。** 日常结尾块每类发现占一行，重要的核查缺口会直接点名。想逐条检查历史问题时，可以单独请 AI 复核。`python -m flowguard check --static --all` 列出静态发现，`python -m flowguard show --last --full` 查看保存的详情。
- **首次体检成本。** 首次建图或检查较大的项目可能更慢。在同一个含 11 个文件的订房示例上，两次首次体检均预先核验了已安装的 FlowGuard。从开始到核实第一处风险，已发布技能用了 5 条命令、阅读 48,616 字节；精简后用了 2 条命令、阅读 4,275 字节。

## 延伸阅读

- [意图指南](./docs/intent-guide.md) · [本地技能参考](./.agents/skills/flowguard/reference.md) · [更新日志](./CHANGELOG.md)
- 升级说明：[4.1](./docs/upgrade-4.1.md) · [4.2](./docs/upgrade-4.2.md) · [4.3](./docs/upgrade-4.3.md) · [5.0](./docs/upgrade-5.0.md) · [6.0](./docs/upgrade-6.0.md) · [7.0](./docs/upgrade-7.0.md)
- 欢迎提[现场反馈 issue](https://github.com/liuyingxuvka/FlowGuard/issues/new?template=field-feedback.md)（请勿带私有代码或数据）。FlowGuard 在本地运行，更新由你主动安装。

由 Dr.-Ing Yingxu Liu (Code-Cat) 个人自费并与 AI 代理共同维护：[GitHub @liuyingxuvka](https://github.com/liuyingxuvka) · [LinkedIn](https://www.linkedin.com/in/yingxu-dr-liu-9b89872a4/) · 许可证：MIT
