# 跨对话比较的离线演练工具

这份副本只处理虚构材料。它不会联系模型、登记正式实验或给出评分。新生成的清单会标明 `panel-v2` 和未登记、未计分。旧演练目录不能混用。原始工具、旧回执和产品仓库保持原样。

## 小样例核对

`test_helpers.py` 只用临时文件和替身。它不生成正式题目，不打开真实参与者会话，不调用 Git、沙箱或项目测试。可在工作区运行以下命令。

```bash
W="${WORK:?set WORK to the external work directory}"
D="$W/audit/panel-v2"
export PYTHONDONTWRITEBYTECODE=1 TMPDIR="$W/tmp"
python3 -B "$W/tools/reap-processes.py" -- python3 -B "$D/test_helpers.py"
```

小样例检查原文传入的字节、拒绝替换原文、错组和错场请求、跨目录互斥、异常中断、日志改写、超额请求、分页、移交新增与删除、改写接续包。它不能证明真实命令或真实会话符合要求。

## 合成材料的准备方式

另行演练前准备好恢复的合成模板、干净的候选源码检出，以及仓库外已经按此检出可编辑安装的隔离环境。控制程序使用 Python 3.11 或更新版本，其标准库足够。系统命令 `python3` 由主持人提供。候选环境中的解释器单独执行沙箱内的命令。所有生成内容均留在本工具目录下。下面的命令只供今后离线演练，示例动作额度不适用于正式实验。

```bash
W="${WORK:?set WORK to the external work directory}"
D="$W/audit/panel-v2"
export PYTHONDONTWRITEBYTECODE=1 TMPDIR="$W/tmp"
run_panel_helper() {
    local panel_file="$1"
    shift
    python3 -B "$W/tools/reap-processes.py" -- python3 -E -s -B "$D/$panel_file" "$@"
}
SRC=/absolute/path/to/clean-candidate
ENV=/absolute/path/to/matching-venv
SHA=full_commit_sha
run_panel_helper panel.py prepare unique-name --source "$SRC" --commit "$SHA" \
    --venv "$ENV" --seed rehearsal-seed --actions 40
run_panel_helper panel.py schedule unique-name
```

主持人保管排表和组别。默认逐项按顺序打开。需做跨题的脚本检查时，在另一个专用目录的 `prepare` 命令上加 `--scripted-order`，再用 `run_panel_helper selfcheck.py 专用目录名`。该开关只允许按脚本挑选演练顺序，不允许多个场次同时打开。材料核对入口为 `run_panel_helper parity.py unique-name`。

## 操作和交接

主持人将排表里的本场编号传给每个命令。各个演练目录共用 `.panel-slot`。进程互斥锁保护每次读写，独占标记从打开前保留到接续包和回执落盘后。目录、清单或编号不符时拒绝操作。未完成的打开或关闭、缺失的日志和未确认的故障会阻止继续。保留现场，先核对本地进程、文件和回执。工具没有自动清锁或重试功能。

```bash
JOB=opaque_job_id
run_panel_helper panel.py open unique-name "$JOB"
python3 -B "$W/tools/reap-processes.py" -- bash "$D/gate.sh" unique-name "$JOB" <<'JSON'
["list"]
JSON
run_panel_helper panel.py close unique-name "$JOB"
```

动作只面向允许的文件，包括 `list`、`read`、`find`、`replace`、`create`、`delete`、`diff`、`history`、`test`。仅 C 组可用 `["guard","new-task","-"]` 获取简报。程序核对本场任务原始字节的摘要后，将这份原文传给命令的标准输入。使用者不能另传文字。查询可用 `["guard","show","--last"]`、`["guard","show","rule.Q101"]` 或在具体名称后加 `"--full"`。脚本会检查简报、测试和补看结果，另记大题简报是否出现目标编号。仅凭编号出现与否无法判断具体规则是否被折叠。

每个有效输入与回包最多 8,192 字节。续页也占用动作额度。主持人的私有目录 `stages/编号/events` 保留实际收到的请求、实际生成的回包、分页正文和逐条串联的摘要。超大请求仅接收前 8,193 字节并标记超限。超额动作也会被记录并拒绝。回执的 `actions` 包括被拒的尝试，`used` 以额度为限。错场或无在场标记时不会向任何场次记账。日志不得交给参与者或直接发给评审。

接续时核对同组同题同链、前后场编号、任务准备清单、原始文件、最终文件、变动和删除清单、事件摘要、前段回执与移交包。仅用允许的项目文件重建本场历史。原始笔记只可追加，历史对话、上次缓存、操作记录和评分材料不会复制过去。工具不能证明同一主机的管理员没有改写整套材料。

## 正式实验仍需的证据

- 在冻结版上重新核对所有输入、普通测试、来源和依赖。当前沙箱沿用演练设计，C 可读完整候选检出，普通两组只读选定依赖。正式使用前应验证独立且等价的环境、真实命令的简报和补查，以及替代大题的独立试跑和折叠证据。
- 另行登记模型、预算、84 场顺序、各项判据、超额及无效处理、接续规则、材料和评分程序摘要。保留预置 60 场、接续 24 场的设计。普通测试与工具提示不能代替独立判据。
- 验证真实入口只提供允许的动作。隔离各场的文件、记忆、配置、凭据和外部工具。主持人和一名工作者共两个名额。每次探针、参与和评审都须按同一限制调度，确认实际模型、独立会话、终止和进程回收。这里的本地锁仅约束这份演练工具。
- 实际判分还需独立业务断言、去组别评审材料和失盲说明。按既定门槛分别统计预置通过数、接续末段通过数和误拦伤害。小样例、脚本演练与历史回执均不计入实验结果。
