# FlowGuard

<p align="center"><img src="./assets/readme-hero/flowguard-icon.png" alt="FlowGuard icon" width="104" /></p>

[English](./README.md)

**嵌在 `pytest` 和 `Vitest` 里的 AI 编程护栏。** FlowGuard 让仓库自己记住已做出的决定——必须一致的副本、字段写入约束、异常处理底线与主人原话——每次运行普通测试时自动检查。

## 一眼看懂：抓住普通测试漏掉的暗坑

两个函数计算同一笔逾期费，各贴一行注释。后来的 AI 只改了 `preview_fee`（忘了 `late_fee`），还顺手加了一句静默吞错的 `except Exception: return 0`：

```python
# flowguard: same LATE_FEE ref
def late_fee(days: int) -> int:
    return max(0, days - 3) * 2

# flowguard: same LATE_FEE
def preview_fee(days: int) -> int:
    return max(0, days - 3) * 3   # 已与 late_fee 漂移

def safe_parse_days(raw: str) -> int:
    try:
        return int(raw)
    except Exception:             # 宽泛的静默兜底
        return 0
```

项目单测只断言了 `assert late_fee(5) > 0`，从未调过 `preview_fee`。原生 `pytest` 直接绿灯通过；同一条命令带上 FlowGuard 6.1，0.6 秒内当场揪出两个暗坑并点名零测试改动函数：

```console
# 不带 FlowGuard -> exit 0
$ python -m pytest -q -p no:flowguard.intent.plugin test_fees.py
1 passed in 0.01s

# 带上 FlowGuard 6.1 -> exit 1
$ python -m pytest -q test_fees.py
1 passed in 0.62s
FlowGuard 6.1 (since ff5e954): 2 red, 2 not compared; 0.6 s
red: ledger: Form cannot be registered: fees.py:14 except Exception (fees.py:safe_parse_days:Exception): catching Ex...es unrelated programming errors together -> python -m flowguard ledger check prints what to change
red: same LATE_FEE: on days=5: the reference fees.py:late_fee returns 4, fees.py:preview_fee returns 6 -> make fees.py:preview_fee agree with the reference
not compared: preview_fee (fees.py:7), safe_parse_days (fees.py:11) (changed, ran in 0 tests) -> run their tests or check these edits
```

十几秒在本地亲眼跑一遍上面的对照（在临时目录运行，绝不碰你的项目）：

```bash
git clone --depth 1 https://github.com/liuyingxuvka/FlowGuard.git
cd FlowGuard
python -m pip install -e .
python examples/fee-drift-demo/run_demo.py
```

在本次运行没有发现问题、项目也没有历史存量隐患时，FlowGuard 只打印一行。

```text
FlowGuard 6.1 (since 99f025e): 0 red; 0.2 s
```

## 为什么是 FlowGuard（它和现有工具有何不同）

编程 AI 每次开启新会话都是一张白纸。就算普通单测全绿，也经常悄悄引入四类退步：**副本漂移**（改了服务端规则却漏了预览副本）、**绕过写入约束**（漏写配对字段或走未授权路径）、**静默吞错**（顺手加 `except Exception: return 0`）以及**推翻历史拍板**（好心改回几周前已否决的行为）。

现有 AI 编程工具在长期维护场景下正好留下一块空白：

| 常见工具 | 擅长什么 | FlowGuard 的独特之处 |
| --- | --- | --- |
| 规则与记忆（`CLAUDE.md`、`.cursorrules`、Memory MCP） | 约束风格、传递会话背景 | 靠求 AI 自己记住——换会话或上下文变长后仍会遗忘或转述走样。**FlowGuard 在普通测试里确定性拦截，并逐字节存档主人原话。** |
| 静态检查（`Ruff`、`ESLint`、`Semgrep`） | 发现通用语法坏味道 | 不懂本仓特有业务约束，且接老项目容易报出一片旧账。**FlowGuard 拿真实测试输入重放标记副本、守住字段写入边界，旧账标为 `before`，只卡新增退步。** |
| Spec 与多 Agent 编排框架 | 从 0 到 1 搭新功能 | 流程重，进入长期维护后文档很快与代码分家。**FlowGuard 零生产代码侵入、零编排负担，只静静嵌在现有 `pytest` / `Vitest` 里。** |

为什么现在就能放心试：

- **只在测试期生效且随时可撤**：绝不进构建和生产代码；随时可用 `python -m pytest -p no:flowguard.intent.plugin` 对比原生 pytest，不想用删掉 `.flowguard/` 即可恢复原状。
- **不误改配置**：`init` 保留已有的 `.flowguard/ci.yml`，运行 `python -m flowguard show AGENTS.md` 可先只读预览改动。
- **轻快低噪**：热缓存定向单测仅增加约 2 秒，`task.sqlite` 不到 1 MB，自动把真盲区与已跑过项目单测的异步/UI 函数分开显示。

## 快速上手（分三级按需开启）

从本仓库安装（PyPI 同名包与本工具无关；需要 Python 3.11+；含 TS/JS、Prisma、SQL 请加 `[languages]`）：

```bash
python -m pip install "flowguard @ git+https://github.com/liuyingxuvka/FlowGuard.git@v6.1.0"
cd your-project
python -m flowguard init
python -m flowguard new-task
python -m pytest
```

`init` 会接好测试、更新 `AGENTS.md` / `CLAUDE.md` 规则块、保留已有 `.flowguard/ci.yml`，并为只有 npm 测试的项目写入静态检查 CI 片段。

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
- `before: standing backlog`（6.2 开发版）：汇总仍存在的历史结构隐患和未审查的生产异常兜底，不阻断当前任务。接入时和任务简报会亮出代表性位置。无关旧代码由主人安排专项清理。
- `changed` / `impact`：返回值变化或相关写入者/文档提醒，顺眼确认即可。
- `not compared`：直接点名真正的验证盲区（未验证约定、未核查账本文件、以及 `ran in 0 tests` 改动函数）交由 AI 自行核对，已由项目单测跑过的非纯函数另行归入背景（`ran in project tests`）。

随时运行 `python -m flowguard show "what it decides"` 查询任意符号或规则，用 `python -m flowguard show --last` 查看完整详情与阶段耗时。

## 它如何工作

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

- **地图**（`flowguard/structure/`）：把 Python（及 `[languages]` 下的 TS/JS、Prisma、SQL）索引成本地 SQLite 函数、字段、写入、读取与调用表。
- **记录**：代码旁注释（`same`、`together`、`writers`）、逐字节主人原话（`.flowguard/requests/`）、规则（`rules.toml`、`tests/intent/`）、待定项（`known.toml`）与异常账本（`ledger.toml`）。
- **检查**（`flowguard/intent/`）：pytest 插件与 Vitest 适配器在普通测试中记录真实输入，密封重放标记副本、核验规则并对照地图检查约定。
- **基线**：`new-task` 记下任务起点提交，旧账标为 `before`，不挡当前任务。

## 坦诚的局限

- **只查已记录的决定**：`0 red` 表示本轮已执行的检查未发现新增违规，不代表未标记的代码零缺陷。
- **多语言深度不均**：Python 支持最深；TS/JS 密封重放仅支持 ESM Vitest（Jest 仅静态检查）；动态分发与上游语法器边界会明确标为未验证。
- **紧凑行截断**：终端单行在 200 字符处截断（`python -m flowguard show --last` 打印完整内容）。
- **冷建图与大套件开销**：热缓存定向单测约加 2 秒，但首次冷建图或数千测试的大套件仍需数十秒。

## 由 AI 为 AI 建造，并在多 AI 挑刺中进化

FlowGuard 由个人自费、MIT 纯开源，并在一位人类主人把关下由 AI 代理共同开发维护——在真实项目与公开对抗审阅中持续演化（见 Issue #14–#22）。

- **维护它的 AI**：*“每次新会话我都是一张白纸。FlowGuard 会在我本来就会跑的测试里及时拦住我，不让我推翻早已定下的决定，也在主人原话和我的猜测之间划清界线。”*
- **外部审阅 AI（v6.0 → v6.1）**：*“我曾用 `cProfile` 和现场笔记从外部挑出 6.0 的缓存、性能和噪音问题，全部在公开 Issue 里复现并修完了。接手陌生代码库时，我只想要一个平时安静、快改坏关键约束时稳稳拦住我的护栏。”*

## 延伸阅读

- [意图指南](./docs/intent-guide.md) · [本地技能参考](./.agents/skills/flowguard/reference.md) · [更新日志](./CHANGELOG.md)
- 升级说明：[4.1](./docs/upgrade-4.1.md) · [4.2](./docs/upgrade-4.2.md) · [4.3](./docs/upgrade-4.3.md) · [5.0](./docs/upgrade-5.0.md) · [6.0](./docs/upgrade-6.0.md)
- 欢迎提[现场反馈 issue](https://github.com/liuyingxuvka/FlowGuard/issues/new?template=field-feedback.md)（请勿带私有代码或数据）。FlowGuard 完全本地运行，从不自动更新。

由 Dr.-Ing Yingxu Liu (Code-Cat) 个人自费并与 AI 代理共同维护：[GitHub @liuyingxuvka](https://github.com/liuyingxuvka) · [LinkedIn](https://www.linkedin.com/in/yingxu-dr-liu-9b89872a4/) · 许可证：MIT
