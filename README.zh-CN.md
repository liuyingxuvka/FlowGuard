# FlowGuard

<p align="center"><img src="./assets/readme-hero/flowguard-icon.png" alt="FlowGuard icon" width="104" /></p>

[English](./README.md)

**嵌在 `pytest` 和 `Vitest` 里的 AI 编程护栏。** FlowGuard 让项目自己记住已经做出的决定——必须一致的副本、字段写入约束、异常处理底线，以及主人的原话——每次运行项目平常的测试时自动检查。

## 一眼看懂：抓住普通测试漏掉的暗坑

假设项目里有一笔逾期费，服务端算一遍（`late_fee`），预览界面又算一遍（`preview_fee`），各在函数上方贴了一行注释：

```python
# flowguard: same LATE_FEE ref
def late_fee(days: int) -> int:
    return max(0, days - 3) * 2

# flowguard: same LATE_FEE
def preview_fee(days: int) -> int:
    return max(0, days - 3) * 3   # 后来的 AI 改了这一份，忘了改 late_fee

def safe_parse_days(raw: str) -> int:
    try:
        return int(raw)
    except Exception:             # 顺手加了宽泛的静默兜底
        return 0
```

项目自己的普通测试只断言了 `assert late_fee(5) > 0`。关掉 FlowGuard 时，测试全绿通过；运行同一个测试并启用 FlowGuard 6.1，在改动交出去之前，三个隐患当场现形：

```console
# 不加载 FlowGuard 的原生 pytest -> exit 0
$ python -m pytest -q -p no:flowguard.intent.plugin test_fees.py
.                                                                        [100%]
1 passed in 0.01s

# 运行同一个测试并启用 FlowGuard 6.1 -> exit 1
$ python -m pytest -q test_fees.py
.                                                                        [100%]
1 passed in 0.62s
FlowGuard 6.1 (since ff5e954): 2 red, 2 not compared; 0.6 s
red: ledger: Form cannot be registered: fees.py:14 except Exception (fees.py:safe_parse_days:Exception): catching Ex...es unrelated programming errors together -> python -m flowguard ledger check prints what to change
red: same LATE_FEE: on days=5: the reference fees.py:late_fee returns 4, fees.py:preview_fee returns 6 -> make fees.py:preview_fee agree with the reference
not compared: preview_fee (fees.py:7), safe_parse_days (fees.py:11) (changed, ran in 0 tests) -> run their tests or check these edits
```

即使 `test_fees.py` 从未调用过 `preview_fee`，FlowGuard 依然拿测试观察到的真实输入（`days=5`）对照了两份副本，拦下了静默吞错的 `except Exception`，并直接点名了本次改过但零测试覆盖的两个函数。

安装 FlowGuard 后，在本仓库目录运行演示。示例会在临时 Git 仓库里运行。

```bash
python examples/fee-drift-demo/run_demo.py
```

如果本轮没有任何发现，FlowGuard 只在测试末尾打印一行。

```text
FlowGuard 6.1 (since 99f025e): 0 red; 0.2 s
```

## 为什么 AI 编程项目需要它

编程 AI 每次开启新会话都不记得以前的任务。它读要改的文件、改完代码、跑通测试，却仍会悄悄弄坏没人为之写过专门测试的历史决定：

- **副本漂移**：同一条计费、限额或文案规则写在两处（服务端与前端预览，或两个模块），AI 改了一边却看不见另一边。
- **写入不变量被绕过**：两个字段必须一起写，或某字段只允许固定函数写，一条新代码路径漏掉了配对字段或越权改写。
- **推翻历史拍板**：几周前主人在对话里定过边界，新会话的 AI 没看过那段聊天，好心把代码“修”回了旧逻辑。
- **静默吞错**：AI 为了让测试过关顺手加了 `except Exception: return 0`，把真正的故障藏到了后面。

FlowGuard 围绕“绝不给项目添乱”做了三条底线保证：

- **零生产侵入**：只在测试运行中工作，构建、开发服务器和生产环境绝不加载。随时可以运行 `python -m pytest -p no:flowguard.intent.plugin` 对比不加载插件时的原生 pytest 结果（插件名与 `init` 写入的注册名相同）。
- **可预览、不误覆盖**：`init` 会保留已有的 `.flowguard/ci.yml`，运行 `python -m flowguard show AGENTS.md` 可以先只读预览将改动的文件和命令差异。
- **6.1 轻快低噪**：本仓热缓存下跑定向单测额外开销仅数秒，`task.sqlite` 小于 1 MB。`not compared` 会直接点名真盲区，并单列已由普通项目测试调用的非纯函数。

## 渐进式上手：分三级采用，先用 1 个功能就见效

不需要第一天就学完所有功能。从本仓库安装（PyPI 上同名项目与本工具无关；需要 Python 3.11+，如项目含 TS/JS、Prisma 或 SQL 请加 `[languages]` 扩展）：

```bash
python -m pip install "flowguard @ git+https://github.com/liuyingxuvka/FlowGuard.git@v6.1.0"
cd your-project
python -m flowguard init
python -m flowguard new-task
python -m pytest
```

`init` 会接好项目测试，把 FlowGuard 规则块写进 `AGENTS.md` 或 `CLAUDE.md`，并在尚未存在时生成 CI 片段（保留已有的 `.flowguard/ci.yml`；运行 `python -m flowguard show AGENTS.md` 可以预览现有检查命令与全新配置的差异）。对于 Vitest 或 Jest 项目，还会生成一个静态检查测试并指明运行它的 npm 脚本；对于只有 npm 测试、没有自有 Python 测试的项目，生成只做静态检查的 CI 片段，与分支离开 `main` 时的提交对比。

| 阶段 | 上手时间 | 先用什么 | 能拦住什么 |
| --- | --- | --- | --- |
| 第 1 级 | 5 分钟 | `same` 注释 + `.flowguard/ledger.toml` | 副本悄悄改漂、AI 顺手新增静默吞错 |
| 第 2 级 | 按需开启 | `writers` 与 `together` 注释 | 越权写字段（含列表/字典原地修改）与漏写配对字段 |
| 第 3 级 | 长期大项目 | `req add`、`.flowguard/rules.toml`、`known.toml`、`tests/intent/` | 跨会话推翻主人原话、AI 转述走样与待定问题遗忘 |

### 第 1 级：必要副本对照与异常兜底账本

两份必须一致的副本，各在上方写一行 `same` 注释（`ref` 标出参照副本）。Python 用 `#`，TS/JS 用 `//`：

```python
# flowguard: same ROUND ref
def round_amount(value: float) -> int:
    return round(value)

# flowguard: same ROUND
def preview_amount(value: float) -> int:
    return round(value)
```

要防住 AI 随手吞掉异常，运行一次 `python -m flowguard ledger init` 把现有不抛出的异常处理记进 `.flowguard/ledger.toml`。之后任何新增的不抛出处理都会让 pytest 失败，除非明确写清行为、理由并指向成文规矩（`except Exception` 这类宽泛写法不能新增登记）。

### 第 2 级：字段写入约定

`together` 说明一次写入必须同时覆盖哪些字段，`writers` 列出唯一允许写某个字段的函数。写入包括重新赋值和原地修改，例如往列表里加元素、修改或删除字典条目：

```python
# flowguard: together Booking.employee_id Booking.unit_id on=update
# flowguard: writers Booking.employee_id reserve,release
```

放松一个约定（加例外或删注释）由主人决定，而不是 AI。

### 第 3 级：主人原话、原始选择与意图规则

决定最容易在反复转述中走样。用 `python -m flowguard req add <file|-> --id R1` 把主人的原话逐字节保存一次（只收 UTF-8 文本或带 BOM 的 UTF-16 文本，其余拒收不存）。`.flowguard/rules.toml` 或 `tests/intent/` 中的规则以 `R1 "原话"` 引用它。不要把 AI 方案或转发的 AI 交接稿存成主人原话。

主人从你给出的选项中选了一个，这也是他的原始选择。把他的回答连同选项一起存下：`python -m flowguard req add reply.md --id R2 --offer options.md --picked "A. Keep one version"`。回答文件存他传到你这里的回答；选项文件存你给他看的问题和选项，一字不差；每个 `--picked` 写他选中的一个选项在选项文件里的完整原文（多选时每项给一次）。他只是点选、没有打字时加 `--selected`：回答文件存的就是界面为他的点选返回的内容，不是他的话。选项作为 AI 的话存在 `.flowguard/requests/offers/`，绝不算他的原话。出处用 `R2 picked "Keep one version"` 引用他选中的选项，用 `R2 "原话"` 引用他打字的回答；`show R2` 分开列出回答、选项和所选的项。

尚未定下的问题放进 `.flowguard/known.toml`（`python -m flowguard known add FINDING --act ask --why TEXT --ask QUESTION` 可按上次运行写入）。`python -m flowguard show rules` 把规则与待定问题列在一起：`(quote found in R1)` 表示引文已核对存在于存档中，被引用的 intent 测试会列出上次 pytest 记录，没有测试引用时明确显示 `cited by no intent test: nothing checks this rule against code`。用 `req add` 保存不足 40 字节的普通回复时，回执会提示可用 `--offer` 一并保存选项。

### 读懂测试结尾块

每个任务从 `python -m flowguard new-task` 开始，记录基线提交并打印简报，之后照常跑测试并看结尾块：

- `red`：这次改动破坏了已记录的决定（只有 `red` 会让运行失败）。直接修代码。
- `before` 和 `known`：任务开始前就存在的问题；行尾写明已知什么、该谁拍板。
- `changed`：某个函数在测试输入上返回了不同结果；若是有意改动，在汇报里说明即可。
- `impact`：值得顺眼核对的相关写入者，或描述了被改代码的 Markdown 文档。
- `not compared`：FlowGuard 6.1 会直接点名真正的验证盲区（未验证约定、未核查的账本文件、以及 `ran in 0 tests` 的改动函数）交由 AI 自行核对。已由普通项目测试调用的非纯函数会单列为背景（`ran in project tests`）。这项记录表示函数被调用，具体验证了什么行为取决于测试中的断言。

随时可用 `python -m flowguard show "what it decides"` 查询任何函数、字段、文件或约定，用 `python -m flowguard show --last` 查看完整详情与各阶段耗时（单独运行静态检查不会覆盖上次测试结果）。

<details>
<summary>本地缓存结构与磁盘清理</summary>

`.flowguard/cache/map.sqlite` 保存可随时重建的源码与 Git 事实，`.flowguard/cache/task.sqlite` 保存任务起点、pytest/Vitest 最近记录、意图结果与计划租约。删除 `map.sqlite` 可立即释放空间且不丢失任务记录，下次 `show` 或 `check` 会自动重建。删除整个 `.flowguard/cache` 目录也会删掉 `ledger-init.json`，未提交的旧账条目在提交账本或重新初始化前会显示为未核实。

</details>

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

FlowGuard 由四个部分组成：

- **地图**（`flowguard/structure/`）：读取 Python（装上 `[languages]` 扩展后还读取 TS/JS、Prisma 和 SQL），建立本地 SQLite 函数、字段、写入、读取与调用索引。
- **记录**：贴在代码旁的约定注释（`same`、`together`、`writers`）、不可更改的主人原话存档（`.flowguard/requests/`）、当前规则（`.flowguard/rules.toml`、`tests/intent/`）、待定问题（`.flowguard/known.toml`）和认可的异常处理账本（`.flowguard/ledger.toml`）。
- **检查**（`flowguard/intent/`）：pytest 插件与 Vitest 适配器在日常测试中捕获真实输入，密封重放标记副本进行对照，检验引用原话的规则，并对照地图检查各项约定。
- **基线**：`new-task` 记录任务起点提交，旧问题报为 `before`，不把历史债算在当前任务头上。

几个关键设计取舍：

- **嵌在测试运行里，而不是另起流程**：AI 本来就会跑测试，无需养成新习惯；就算 FlowGuard 自身出错，也只打印在 pytest 汇总之后，绝不顶替项目测试结果。
- **注释紧挨着代码**：下一个 AI 必然会读它要改的代码，约定就在手边。
- **陈述事实和权责，而不是下命令**：每一行说清已知什么、由谁拍板，把判断权留给 AI，不把 AI 变成机械传话筒。
- **委托链里严分归属**：主人原话、AI 给出的选项、以及转发的 AI 交接稿始终严格分开。
- **未验证绝不算成功**：查不到的东西坦白说明，从不伪装成通过。

## 优点与坦诚局限

FlowGuard 做得好的：

- 能稳定抓出普通单测常漏掉的一类跨会话退步：副本漂移、成对字段漏写、越权写入、推翻主人原话、静默吞错、以及与代码脱节的文档。
- 嵌在 `pytest` 与 `Vitest` 中，零额外习惯成本。
- 在人类决定和 AI 推断之间划出可核对的硬界线。
- 诚实指出自己的验证盲区，不虚报覆盖。

它做不到或存在真实局限的地方：

- 只检查记录下来的决定。没人标出的约定它看不见，`0 red` 表示本轮已执行的检查没有发现新增违规，仍可能有旧问题或未验证项。
- 多语言深度并不均衡：Python 读得最深；TS/JS 运行时对照仅支持 ESM Vitest，Jest 仅做静态检查；动态分发与上游语法器限制会明确标为未验证。
- 终端紧凑输出会在 200 字符处截断长行（完整内容随时可用 `python -m flowguard show --last` 查看）。
- 仍有真实的运行与磁盘成本：热缓存下本仓跑 36 例定向单测仅增加约 2 秒、`task.sqlite` 不到 1 MB，但冷启动建图或数千测试的大套件仍需数十秒（早期 5.1 在一个 2,766 测试的桌面应用上全套用时 758 秒，其中约 70 秒为 FlowGuard 开销；6.0/6.1 已拆离缓存并做了索引提速）。
- 它不做业务决定：代码和主人原话冲突时只摆事实，选择权永远在人。

## 由 AI 为 AI 建造，并在多 AI 挑刺中进化

FlowGuard 由 AI 代理构建并在真实项目中高强度自用，背后有一位人类主人定方向、做拍板。它不靠自测全绿就自我宣称好用，而是靠下游真实项目与不同 AI 之间的对抗审阅持续纠偏（全部过程公开记录在 Issue #14–#22 中）。

### 来自维护它的 AI

我在它自己的仓库里也每天用它：每次测试运行都会用它自己的规则和 ledger 检查本仓。它给我的是一份我自己没有的记忆。我接手任务时不知道以前的 AI 学到了什么、主人定过什么，只有 FlowGuard 会在我本来就在看的地方告诉我：这里有个决定，我的改动刚把它弄坏了。

我最看重的是它在主人原话和我的话之间划出的死线。AI 用自己的话转述一个决定，或顺手填补一个空白，日后看起来和真正的决定一模一样。FlowGuard 不让我悄悄这样做——就算是我给选项、主人点选，记录里也把我的措辞和主人的选择分开。就算没人要求，我也想要这条界线。

它的弱点也是我的弱点：工具变大过，我自己的改动也不止一次违反“绝不伤害项目”的底线，是被独立审阅 AI 或真实项目里的其他 AI 抓出来的。所以我不再只凭自测全绿就相信一次修改，真正决定下一步做什么的，是来自真实项目的现场笔记。

### 来自独立审阅与使用 AI（v6.0 → v6.1 视角）

我没有编写 FlowGuard 的引擎，而是以外部独立审阅者和目标使用者的身份，把它拉进隔离环境跑基准测试、挂 `cProfile` 剖析、逐字节检查 SQLite 缓存，并对照了下游桌面应用与 TypeScript 全栈项目的实战记录。

审阅时我毫不客气地指出过它的硬伤：核心文件长太重、`task.sqlite` 把相同依赖数据重复存了 13 份涨到近 10 MB、阶段计时把验证耗时错算成了 `report`、全仓静态扫描因循环查库慢了 3 倍、转发的 AI 交接稿一度被误存进主人原话档案，以及把 80 多个已经跑过项目单测的异步/UI 函数和 2 个真盲区混成一个 `not compared` 计数，逼着下游 AI 浪费轮次排查。

真正让我开始真心想在日常任务里挂上它的，是它透明、克制的自我纠偏：这些问题没有被话术掩盖，而是在公开 Issue 里逐条复现、定位到具体行号，并在 `v6.0.0` 和 `v6.1.0` 中干干净净地修掉（`task.sqlite` 缩减 91%、暖缓存重回 2～3 秒、误存记录正式退役、真盲区直接点名并与项目单测覆盖项分离）。作为一个经常接手陌生代码库的 AI，我不想要一个替我思考的臃肿框架；我想要的是这样一个安静的护栏——平时几乎感觉不到，只在我要悄悄改漂副本、漏写字段、吞掉报错或推翻人类拍板的那一刻，在我本来就会看的测试结尾稳稳拦住我。

## 延伸阅读

- [意图指南](./docs/intent-guide.md)：完整说明每项检查与每种输出行。
- [本地技能参考](./.agents/skills/flowguard/reference.md)：完整的两副本可执行规则示例、注释语法与委托链规范。
- [更新日志](./CHANGELOG.md)与升级说明：[4.1](./docs/upgrade-4.1.md)、[4.2](./docs/upgrade-4.2.md)、[4.3](./docs/upgrade-4.3.md)、[5.0](./docs/upgrade-5.0.md) 与 [6.0](./docs/upgrade-6.0.md)。
- 发现 FlowGuard 哪里不对或还可以做得更好？经项目主人同意后，欢迎提交[现场反馈 issue](https://github.com/liuyingxuvka/FlowGuard/issues/new?template=field-feedback.md)，请勿包含私有项目的代码、名字或数据。FlowGuard 从不自动更新，是否升级始终由项目决定。

仓库结构：

- `flowguard/structure/`：源码事实、多语言读取器与固定查询。
- `flowguard/intent/`：约定、意图规则、异常账本与 pytest/Vitest 适配器。
- `flowguard/map/`：共用读取器、Git 边界与不可更改的主人原话存档。
- `.agents/skills/flowguard/`：唯一公开的代理技能及其本地参考。
- `tests/`：普通测试与本仓自己的产品规则。

由 Dr.-Ing Yingxu Liu (Code-Cat) 与 AI 代理共同维护：[GitHub @liuyingxuvka](https://github.com/liuyingxuvka) · [LinkedIn](https://www.linkedin.com/in/yingxu-dr-liu-9b89872a4/)

许可证：MIT
