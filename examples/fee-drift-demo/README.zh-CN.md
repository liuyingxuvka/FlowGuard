# 自动检查全绿，究竟查到了什么？

[English](README.md) · [演示脚本](run_demo.py)

第一天接入，FlowGuard 就能提示现有代码里的风险，例如捕获范围太宽、可能掩盖错误的异常处理。
项目特有的业务要求需要团队说明。把重要决定和代码关联起来，以后换了开发者或 AI，
即使没有当时的聊天记录，也能按原来的决定核对。

## 一处改动，两种测试选择

举个例子，团队用 `same LATE_FEE` 标明两处独立计算必须得出相同费用。
后来有人只改了离线出账的费率。下面两次运行的**代码完全相同**，只改变选中的测试。

| | 只跑无关测试 | 运行计费测试 |
| --- | --- | --- |
| 普通测试结果 | 1 项通过 | 2 项通过 |
| FlowGuard 核对了两处计算吗？ | 没有。没记录到计费输入。 | 核对了。同样逾期 5 天，一边收 4，另一边收 6。 |
| 自动检查的测试步骤 | **通过** · 退出码 0 | **失败** · 退出码 1 |
| AI 应该怎么做？ | 补跑相关测试，不能声称已核实。 | 查原决定，修正不一致。 |

第三次运行前，我们恢复了费率，又加了一个测试，直接核对**两边各自都应收 4**。
即使两边结果相同，也可能一起算错。

## 亲自复现

在这份源码的根目录，使用独立的 Python 3.11 或更高版本环境，确保能使用 Git，然后运行

```bash
python -m pip install -e .
python examples/fee-drift-demo/run_demo.py
```

[演示脚本](run_demo.py)只在临时仓库里操作。开头的例子还包含异常处理问题，下面这组对照单独看费率改动。
这是演示脚本根据三次实际测试打印的摘要。

```text
LATE_FEE | unrelated test | not compared (no inputs) | exit 0
LATE_FEE | fee tests      | mismatch (4 vs 6)        | exit 1
LATE_FEE | after repair   | confirmed (4 vs 4)       | exit 0
```

中间那次失败是预期结果。只有复现出预期结果，演示脚本才会成功退出。
最后一行有针对这张账单的测试，其他输入和业务要求仍需各自的证据。

## 放到自己的自动检查里

项目已接入 FlowGuard 时，在 GitHub Actions 的 `pull_request` 任务中，
给取回代码的步骤设置 `fetch-depth: 0`，确保能读到目标分支的基准提交。
安装项目和测试依赖后，在同一个工作目录运行下面两步。
演示在本地模拟选择测试，使用改动前的提交作为对照。

```yaml
- name: Run project tests
  run: python -m pytest -q --flowguard-base "${{ github.event.pull_request.base.sha }}"
- name: Show the FlowGuard report even if tests failed
  if: ${{ !cancelled() }}
  run: python -m flowguard show --last --full
```

保留测试步骤的退出状态，确认看到的是本次报告。即使检查全绿，也要核实
`not compared` 或 `not checked in this run` 指出的缺口。普通测试被跳过和某条约定没核对是两件事。
这份报告无法给出所有业务规则的覆盖百分比。
