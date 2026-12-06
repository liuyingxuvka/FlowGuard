# FlowGuard

<p align="center">
  <img src="./assets/readme-hero/flowguard-icon.png" alt="FlowGuard icon" width="96" />
</p>

<p align="center">
  <strong>给你的编程 AI 装一道忘不掉的护栏。</strong><br />
  一个免费、纯本地运行的 AI 技能：普通测试全绿时，照样帮你拦住被 AI 悄悄改坏的代码。<br />
  <sub>100% 本地运行 · MIT 开源 · 适配 Claude Code / Codex / Cursor / Antigravity · 支持 Python / TS / JS / Prisma / SQL</sub>
</p>

<p align="center">

[English](./README.md)

</p>

每次新开对话，编程 AI 都像失忆一样从零开始。就算项目测试全绿，它也随时可能悄悄改漂一处重复规则、顺手写句 `except Exception: return 0` 把报错吞掉，或者把你上周刚拍板的决定改回去。

**你不需要懂 pytest、不用背任何命令行、也不用自己写特殊注释。** 把 FlowGuard 直接交给你的 AI，安装、体检、守卫、用大白话汇报全由 AI 代劳。

## 30 秒开箱：把这句话发给你的 AI

适用于 **Claude Code、Codex、Cursor、Antigravity**，或任何能读文件、跑命令的编程 AI；也可以直接把[技能目录](./.agents/skills/flowguard)丢给它。

```
请先阅读 https://github.com/liuyingxuvka/FlowGuard 里的 .agents/skills/flowguard/SKILL.md，
帮我给当前项目做一次只读的 FlowGuard 体检。需要安装先问我，不要改动我的项目文件，
挑出最值得注意的 2～3 个真实隐患，用大白话告诉我。
```

接下来会发生什么：

1. **零入侵本地体检** — AI 会在你电脑的临时副本里扫描，原项目一个字都不会动，代码绝不上传。
2. **大白话出报告** — 不甩工具黑话，直接指给你项目里最容易悄悄翻车的 2～3 处真实位置。
3. **你点头才开启** — 看完报告随时可以停；只有你明确同意，AI 才会在开发/测试环境开启自动守卫（不想要时随时可以让 AI 干净撤回）。

## 测试全绿时，AI 最容易悄悄干的 4 件坏事

| AI 悄悄干了什么 | 真实翻车场景 | FlowGuard 怎么拦住它 |
| --- | --- | --- |
| **把副本改漂** | 改了在线结账的逾期费率，忘了独立的离线 CSV 账单任务里还有一份 | 把真实测试输入自动重放到两处副本，结果一对不上立刻报错 |
| **把报错吞掉** | 为了让异常消失，顺手加上 `except Exception: return 0` 掩盖真问题 | 自动拦截所有新增的宽泛或未登记静默吞错代码 |
| **绕过写入规矩** | 从捷径直接篡改关键字段，或改了一个字段却漏改配对字段 | 强制检查哪些函数允许写该字段、哪些字段必须成对修改 |
| **推翻旧决定** | 新开一个对话后，好心把你上周明确拍板的产品规则改回去了 | 逐字节存下你的原话，把写进规矩的决定直接放进测试里核验 |

## 真实抓虫对比：普通测试全绿 vs. FlowGuard 拦住

假设你的系统有两处独立运行、必须遵守同一逾期费率的逻辑：在线结账服务（`checkout/fees.py`）和离线导出 CSV 任务（`batch/fees.py`）。一次改动中，AI 把离线费率从每天 `2` 改成了 `3`，还顺手加了一个出错就悄悄返回 `0` 的解析函数：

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

但项目里的**两个普通单测全绿通过**（`2 passed`，退出码 `0`）——一个只测在线结账第 5 天，另一个只测离线导出第 3 天宽限期。用**完全相同的测试命令加上 FlowGuard 6.2**，退出码立刻变 `1`，一次揪出 3 个问题：

```console
red: ledger: Form cannot be registered: batch/fees.py:13 except Exception (batch/fees.py:safe_parse_days:Exception): catching Exception hides unrelated programming errors together -> python -m flowguard ledger check prints what to change
red: same LATE_FEE: on days=5: the reference checkout/fees.py:late_fee returns 4, batch/fees.py:export_fee returns 6 -> make batch/fees.py:export_fee agree with the reference
not compared: safe_parse_days (batch/fees.py:10) (changed, ran in 0 tests) -> run their tests or check these edits
```

> **平时你根本不用自己读上面这段日志——你的 AI 会直接用大白话告诉你：**
> *“等一下，普通测试虽然全绿，但 FlowGuard 帮我拦下了两个隐患：① 同样逾期 5 天，`checkout/fees.py` 算 4，`batch/fees.py` 算成了 6；② `safe_parse_days` 里新加了一句 `except Exception: return 0` 会把真报错吞掉，而且没有任何测试跑到。我现在把这两处一起修好再交给你。”*

<details>
<summary>想在本地亲自复现这个对比？（只建临时目录，不碰你的项目）</summary>

演示脚本会在临时目录里新建一个一次性 Git 仓库，把原生 `pytest` 和 FlowGuard 6.2 的运行结果并排打印出来。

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
| **提示词与记忆**（`CLAUDE.md`、`.cursorrules`、Memory MCP） | 提醒 AI 偏好与上下文。 | 逐字节留住你的原话，把已经定下的规则放进测试里确定性执行，不靠 AI 记性。 |
| **静态检查**（Ruff、ESLint、Semgrep） | 查通用语法与风格问题。 | 查你项目专属的业务约定（例如两处计费必须一致），并把旧账记进基线，不挡今天的工作。 |
| **规格工具与多 Agent 框架** | 规划新功能或编排多个 AI。 | 不侵入线上代码、不另起沉重流程，只安静嵌在你原本就会跑的 `pytest` / `Vitest` 里。 |

## 给 AI 和进阶开发者的参考

下面的命令和约定由 AI 维护，你无需手敲。想手动配置或审计时，可以展开查看。

<details>
<summary>安装、接入检查和读懂结果</summary>

在开发或测试环境里使用 Python 3.11+ 和 Git。从本仓库安装已发布的 `v6.2.0`。PyPI 上的同名项目与 FlowGuard 无关。项目包含 TS/JS 时，用第二条替代第一条。Prisma 和 SQL 的读取器已包含在基础安装中。

```bash
python -m pip install "flowguard @ git+https://github.com/liuyingxuvka/FlowGuard.git@v6.2.0"
python -m pip install "flowguard[languages] @ git+https://github.com/liuyingxuvka/FlowGuard.git@v6.2.0"
```

启用前，AI 会按[技能说明](./.agents/skills/flowguard/SKILL.md)先给你看会改哪些文件。清单包括开发说明
（`AGENTS.md`、`CLAUDE.md` 中已有的 FlowGuard 规则块）、测试和 CI 配置、需要调整的 npm 测试设置、
兜底账本和本地缓存。如果自定义设置或链接指向项目外，AI 会把实际目标也列出来。具体路径见
[启用写入清单](./.agents/skills/flowguard/reference.md#setup-write-inventory)。你同意后，AI 才启用检查，
把 `git status --short` 和 `git diff` 给你看，再跑项目平时用的测试。pytest 项目也可以手动执行下面这些步骤。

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

主人从你给出的选项中点选时连同选项一并保存：`python -m flowguard req add reply.md --id R2 --offer options.md --picked "A. Keep one version"`。回答文件存他传到你这里的回答；选项文件存完整选项并作为 AI 话存在 `.flowguard/requests/offers/`；仅点选未打字时加 `--selected`：回答文件存的就是界面为他的点选返回的内容，不是他的话。
出处用 `R2 picked "Keep one version"` 或 `R2 "原话"` 引用。不足 40 字节的普通回复会提示可用 `--offer` 一并存选项。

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

如果项目由旧版本接入，请重新运行 `python -m flowguard init`，把 pytest 检查改为可选。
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
