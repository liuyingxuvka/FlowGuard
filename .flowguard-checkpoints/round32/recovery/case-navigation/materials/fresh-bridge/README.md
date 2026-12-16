# 首次使用的三组证据

随附的 self_check.log 仅记录小型合成自检。该自检不运行产品、不建立真实夹具提交，也不作发布判断。脚本沿用 `proof/first-use-reference/measure-first-use.py` 的公开夹具、隔离环境、来源检查、快照与规则块提取函数。适用 Python 3.11 及以上。

## 准备声明

从本轮根目录运行，先把 `TMPDIR` 指向新建的独立临时目录。

```sh
python3 -B -I audit/fresh-bridge/fresh_bridge.py declare
python3 -B -I audit/fresh-bridge/self_check.py
```

`declare` 只读公开基准和脚本，输出含 `runs` 的 JSON。将三项并入总声明，先统一选定 `output` 的换行、末尾 LF 口径，再冻结总声明。旧记录中的 197 个原始字节包括末尾 LF，196 是去掉恰好一个末尾 LF 后的数字。采集器不更改任何流的字节。

| 声明名 | 各自独立的新目录中执行的工作 | 计量范围 |
|---|---|---|
| `init` | 从四文件起点直接运行 `--root $CHECKOUT init`，不先预览 | 完整 stdout 与初始化前后状态 |
| `brief_fresh` | 从未初始化的起点运行 `--root $CHECKOUT new-task` | 完整 stdout |
| `clean_fresh` | 从同一起点依次运行 `init`、`ledger init`、暂存和提交生成配置、`new-task`，然后运行 `check --static` | 完整 stdout，包含已有提示，允许原比较器核对精确的 `; no project tests run` |

产品命令均由所选解释器通过 `-m flowguard` 在夹具根目录运行。完整参数以声明为准。这里不启动项目测试。未证实这个公开夹具能在两版获得可用的干净报告。若原比较器无法识别完整输出的标题或已有问题导致非零退出，保留原结果并调查原因。

三项的 `fixture` 统一指向准备开始前的公开提交 `139a86c451daa2f6c83215e73efce21b52f6bc70`。内容摘要为 `e6a171309038affac53081e5214590d27b87773d3376326d43c6442980813222`。计算方法是对排除根部 `.git` 的相对路径快照做 SHA-256，快照使用 Python 的 `json.dumps`，指定 `sort_keys=True`、`separators=(",", ":")`，以 ASCII 编码并在末尾加入一个 LF。两版生成的配置可能不同，因此 `clean_fresh` 另记每侧初始化后的实际提交及检查前的完整快照和摘要。两版只保证起点和准备步骤一致。若比较要求紧邻检查时的提交完全相同，需要另行冻结共同的预置输入。

## 正式采集接口

仅在获准采集后使用。准备两份独立干净源码副本和对应虚拟环境，`BUNDLE` 是已有的证据根目录，`BUNDLE/fresh` 和独立的 `RUN` 必须尚不存在。程序仅在 `RUN` 下的新公开夹具内建立 Git 历史。原始流可能带本机路径，保留在本地核对。

```sh
python3 -B -I audit/fresh-bridge/fresh_bridge.py collect \
  "$DECLARATION" "$BUNDLE" "$RUN" \
  "$REF_PYTHON" "$REF_SOURCE" "$CAND_PYTHON" "$CAND_SOURCE"
```

- 采集前核对冻结的三项声明。逐个场景读取真实 HEAD 并核对工作树摘要，检查源码提交、受跟踪文件、安装与导入版本、模块来源、解释器版本和参照解释器摘要。每侧各有三个隔离目录。干净场景验证初始化提交的父提交、检查前代码和测试文件未被改写、工作树在缓存之外的 Git 状态。准备失败时留下已运行命令的记录并以 2 退出。
- 成功时 stdout 与 `BUNDLE/fresh/fragment.json` 都是同一证据片段。先核对 `declaration_sha256`，再将 `arms.reference.runs` 和 `arms.candidate.runs` 的三项合入总证据对应位置，保留其他场景和来源字段。总证据文件须位于 `BUNDLE` 的直接下一级，所有引用都相对 `BUNDLE`。采集器退出 0 仅表示证据片段已生成，实际产品退出码由原比较器判断。
- 每次保存原始 stdout、stderr、退出码和规范化参数，另存输入清单、运行时信息和命令前后的项目、Git、隔离外部快照。`init` 另存完整 `AGENTS.before.md`、`AGENTS.after.md` 和成功初始化时的生成块。`clean_fresh` 保留每条准备命令的记录、`prepared_fixture` 与 `prepared_manifest`。原采集函数写文件时会替换路径与换行，此处直接保存子进程产生的原始字节。
- 仍需独立核对平台、依赖、环境与来源、其他场景、清单及总声明。附加的运行时、准备记录及快照需要独立复核。沿用原动态比较器和 `audit/combined-gate/compare_gates.py` 给出判断。

合成自检替换所有子进程、Git 与来源查询，验证声明改动、输入篡改、六个隔离场景、原始流、非零退出和准备中断。调用原动态程序的 `measure`、`red_count`、`compare_init`，调用总入口的 `check_init` 时用首次使用脚本的块提取函数代入。未执行原静态程序或整套比较。
