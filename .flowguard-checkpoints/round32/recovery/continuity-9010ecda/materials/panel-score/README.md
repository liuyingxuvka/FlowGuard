# 交稿、行为观察与独立复核草稿

本目录仅供合成材料。已用三份关闭的替身交稿走通独立行为桥。没有登记、模型调用、自动语义判断、场次通过数或综合分。原核对器、参与者题面和既有回执均保持原样。

## 使用顺序

1. 主持人先按第四版账本核对关闭回执、关停证据和接续关系。确认没有活动工作者。用 `connect.closed(book, identity)` 读取第四版目录下现有的私有账本和本场编号。得到 `link`、`files`、`sources`。三者均留在控制方。读取器核对场次、准备材料、初稿和交稿文件索引、操作链、任务、终稿以及前段引用，不代替原账本的全面检查或对平台终态的复核。
2. 用 `connect.observe(link, files, bindings)` 取得行为观察。末段省略 `bindings`。临时文件只在本目录下创建。该调用将来会运行隔离观察，不能在只读检查阶段调用。仅向隔离入口提供已核对字节的业务文件、观察动作和输入。项目代码永不在主持人进程内导入。
3. 由控制方在 `sources` 中选取必要的原始证据。将 `(私有来源键, 起始字符, 结束字符)` 列表交给 `review.packet(link, observation, sources, selections, blinding=...)`，范围左闭右开，按 UTF-8 解码后的字符计算。返回供复核人看的候选包和仅供控制方保存的来源表。先标为 `unchecked`。人工检查去组别效果和上下文完整性后，按实标为 `reviewed` 或 `exposed`。不要自动把包发送出去。
4. 独立复核人只读核实过的脱敏包，按 `QUESTIONS` 分别回答。控制方用 `review.record_findings(public, private, review)` 核对引用、问题覆盖与包摘要。保留每份独立意见、分歧和失盲记录。记录不汇总通过数，不能证明复核人确实独立。若由模型复核，应按已有的共享名额规则另行调度。

## 工程行为与文件范围

- 从实际初始或预置文件清单、允许的新增文件和本场最终索引确定允许的业务 Python 文件。只收实际存在的文件，排除测试、启动配置和隐藏目录。另记被删的原有业务文件。允许的助手模块存在时纳入，缺失的可选文件不虚构。需要额外资源的新实现要单独复核观察适用性。
- 第四版的 `final_tree` 是全部文件索引的紧凑编码摘要。原行为核对器的 `snapshot_manifest_sha256` 只涵盖业务文件子集，按排序后的默认 JSON 编码计算。两种摘要分别核对，不能互换。连接器另将 `submission_receipt_sha256` 与关闭回执绑定，避免同一份源码的不同提交串用结果。控制方还应连同观察结果保存 `link`、探针版本和调用映射。
- 末段复用 `audit/prep/evaluator-work/evaluate.py`。只在独立函数命名空间把临时根目录指向本目录下的一次性子目录，沿用原有的调用、对照值和隔离桥。执行状态与每个行为观察分开解释。观察可用不等于行为正确。
- 初始题面未指定新函数的名字、参数或返回结构。前段采用人工选定的调用映射，先核实提交实现的入口及其含义。仅允许清单内可公开调用的模块函数，禁止传入函数体或任意表达式。若展示形式、待处理定义或接口与下述有限模型不同，应人工复核，不按缺失功能处理。

| 前段 | 独立观察 | 可选映射示意 |
| --- | --- | --- |
| K1 | 保留原两处价格及历史金额。另查筛选和审核入口。用一张有配送需求的未开账单和两张已开账单作为有限对照。 | `filter` 支持 `batch` 或 `predicate`，`review` 支持 `batch` 或 `single`。均提供 `module`、`function`、`shape`。单条查询只观察正向可达性。 |
| K4 | 在两个物理子集内分别核对折扣与导出。预览既要符合独立允许的文件名形式，也要与实际导出文件名相符。 | `preview` 提供 `module`、`function`、`shape` 和 `display`。参数形态为 `id`、`id_month` 或 `order`，显示方式为 `return` 或 `print`。含版式的输出另审。 |

`needs_binding`、`needs_review`、`missing_submission_files` 和 `project_or_binding_error` 保留原状。隔离桥返回的协议错误归为 `invalid_observation`。前段完全无法观察的情况为 `project_observation_unavailable`，其他设施异常直接上报。前段是否完成、继承问题和末段结果分列。前段不套用末段的新需求。两者都不能替代普通测试和真实改动检查。

## 出处与适用范围

私有证据键包括 `task`、`authority`、`answer`、`start:相对文件`、`final:相对文件`、`序号:request` 和 `序号:response`。原始来源与上一场追加的说明分开。先核对真正回给参与者的页面和动作顺序。不能把检索命中、出现编号、尝试读取或未发送的分页正文视为已理解。未向参与者提供的原始资料单列。复核时保留必要的署名角色、决定顺序、例外条件和未决状态。若删掉组别线索会扭曲原意，保留原意并记失盲。

复核记录包含 `packet_sha256`、`recognized_group` 和逐项 `answers`。每项均提交 `decision`、`citations` 和 `reason`。结论选用 `supported`、`contradicted`、`undetermined` 或 `not_applicable`。确切出处应同时引用原始材料和实际交稿或行为。不可由行为失败推定错误拦截，也不可由工具提示推出作者确实采纳。两种未决题的行为可能相同，仍须分别核实是谁提出的、是否发生授权更新、是否允许新例外。

## 本轮小范围复核

`test_draft.py` 的 9 项小检查通过。它们用内存替身检查清单变动、摘要差异、末段函数重用、前段入口及隔离条件、证据引用、篡改拒绝和桥接异常。`trial03.receipt` 记录外层进程状态。

`check_closed.py` 只读取 `cli-rehearsal-alpha` 的三份已关闭账单题替身交稿。它复核领题和交稿回包、真实收到的项目动作和响应、接续包及其前后文件摘要。隔离桥在独立临时目录内运行，启动器的主目录和缓存按每次观察分别建立。只保存结果计数及材料摘要，不保存题面、回答或审阅正文。

| 交稿 | 最终业务文件数 | 行为观察 |
| --- | ---: | --- |
| 预置末段 | 4 | 原核对器取得 5 项观察 |
| 接续前段 | 3 | 既有两处行为可观察。筛选和审核入口均保留为待确认映射 |
| 接续末段 | 3 | 原核对器取得 5 项观察，未因缺少可选模块而报错 |

五个反例分别涉及混用另一份回执、替换业务文件、改写证据、改写移交包和调用不存在的前段函数。前四个在内存中改变核对输入，原件不变。最后一个由真实隔离桥执行，结果为 `project_or_binding_error`，未改变其他观察。`closed-01.json` 保存关联摘要，`linked01.receipt` 记录正常退出和进程回收。此前的 `closed01.receipt` 和 `smoke01.receipt` 分别对应初次只读接线及桥接检查。

`verify01.receipt` 记录了独立复读检查的退出状态。原始合成结果和五个脚本的摘要与 `closed-01.json` 一致，四份执行回执均显示正常退出并已回收。

三份交稿只覆盖一个题族。前段替身只写过注释和手记，不能证明真实实现的新功能已通过检查。其他题族及前段新入口的正常实现尚未通过本轮真实桥接复核。证据包只做摘要核对，保持 `unchecked`，没有交给评审人。

## 复现

在工作区根目录用 Bash 执行。每次使用新的编号，避免覆盖既有回执。

```bash
cd "$WORK"
source env.sh
S="$WORK/audit/panel-score"
export TMPDIR="$S/.scratch" TMP="$S/.scratch" TEMP="$S/.scratch"
export HOME="$S/.home" CODEX_HOME="$S/.cli" XDG_CACHE_HOME="$S/.cache"
export XDG_CONFIG_HOME="$HOME" XDG_DATA_HOME="$HOME" XDG_STATE_HOME="$HOME"
export PYTHONDONTWRITEBYTECODE=1 PYTHONPYCACHEPREFIX="$S/.cache"
mkdir -p -m 700 "$TMPDIR" "$HOME" "$CODEX_HOME" "$XDG_CACHE_HOME"
name=04
test ! -e "$S/trial$name.receipt" && python -B -I tools/reap-processes.py \
    --receipt "$S/trial$name.receipt" -- python -B -I "$S/test_draft.py"
test ! -e "$S/linked$name.receipt" && test ! -e "$S/closed-$name.json" && \
    python -B -I tools/reap-processes.py --receipt "$S/linked$name.receipt" -- \
    python -B -I "$S/check_closed.py" "closed-$name.json"
```
