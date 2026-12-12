# FB19 的五个判断点

在正式 7.0.0 源码 `1978ef770b86001ab427941ea8888c304fefbe3d` 上核对，包版本 `7.0.0`。用 Git 确认工作树前后为空并验证 6 份源码的字节哈希。五个是实际判断表达式的数量，分布在三条源码行上。行号和模块都来自该提交。

| 判断点 | 规则和真实测试连接 | 现有普通输入及可判别的反例 |
| --- | --- | --- |
| `flowguard/structure/paths.py:15`，`project_code` 的 `_lexical(filename, root)` | `PROJECT_CODE` 经 `PROJECT_OBSERVATION`→`PROJECT_SOURCE` 读取 `project_code`，普通测试 `test_project_anchor_case`。正式校准节点 `[source]`。 | `source` 取真，空文件名、同名前缀兄弟项目、相对文件名取假。反转时现有普通源码用例和相对路径用例的最终答案变了。 |
| `paths.py:32`，`_lexical` 的 `bool(filename)` | 同一 `PROJECT_CODE` 的被调用函数。 | 普通 `empty` 走假和短路，普通非空路径走真。反转会让 `source`、`ordinary_dot_directory` 被误拒。 |
| `paths.py:32`，`and` 组合 | 同上。 | 现有 `source` 和 `relative` 分别得到真、假；只改成 `or` 时，现有 `relative` 从假变真。它的测试现场当前目录就是项目，故此反例能区分具体功能退步。 |
| `paths.py:32`，标准化后缀分隔符的 `startswith` | 同上。 | `source` 通过，`sibling` 和 `relative` 拒绝。`empty` 确实不执行第二项，是合理短路。反转会改变 `source` 和 `relative` 的最终答案。 |
| `flowguard/intent/sources.py:271`，`authority` 的 `quote_matches(decoded[0], src.quote)` | `QUOTE_WORDS` 经 `AUTHORITY_OBSERVATION`→`SOURCE_AUTHORITY` 取 `authority` 结果首项，普通测试 `test_authority_anchor_case`，正式校准节点 `[EXACT]`。同一个 `QUOTE_WORDS` 另有 `QUOTE_OBSERVATION`→`QUOTE_MATCH` 的独立函数连接。 | `EXACT`、`WHITESPACE`、`ELISION` 取真；`REVERSED`、`CHANGED`、`EMPTY`、`ONLY_ELISION` 取假。反转后全部七个正常输入的独立预期不符。普通源引用回归也核对真实 `doc quote gone` 的新红和旧账。 |

公开规则和连接位于 `tests/intent/archive_and_sources.py:6–45` 和 `tests/intent/anchor_connections.py:5–21`，场景由实际 `loader._bind_scenarios` 和源码锚点解析重建。上述五个都在现有普通用例的入参覆盖中；直接运行旧版安装的 `sites.probe_code` 与本地的 Python 测试函数，观察到五个各至少一真一假，再各反转一次验证确实会改变已有用例的实际答案。进程内安装的临时代码已自动恢复，没改源码或测试文件。两项独立原有测试函数实际调用通过，外部虚拟环境运行命令见 `command.txt`，子进程退出码 `direct.exit=0`、空 `direct.stderr`、完整脱敏证据 `proof.json`。工具外层曾返回 1，独立捕获的子进程退出码和完整收据为 0。

- 结构侧的独立断言是 `tests/structure/test_fact_parts.py:66–76` 的批量/逐项路径边界。路径规则里 `relative` 已有明确字面回归行（`archive_and_sources.py:24`），正好能拦住所列较难的组合变化。空文件名在现有普通事件参数和规则字段中，权威引用的空串也是现有普通事件参数，规则谓词早已拒绝两者。两个空值都没有单列字面行；此次实跑给出了独立明确的拒绝预期，已发现的五个变化均被已有具体输入区分。
- 权威文档侧的独立断言是 `tests/intent_engine/test_sources_strict.py:404–415` 的非严格文档引用，在当前任务删掉原句应红、任务开始前已删应报旧账。严格目录的精确比对是另一条执行路径，不能算作 271 行的证明。
- 这些场景的普通测试结果来自已录制的真实测试。正式源码 `flowguard/intent/calibration.py:275–283,359–378` 会在发现生产函数已被插桩时拒绝把原先场景结果当成这次插桩的结果。本地直接验证了这道判断在装入受控探针后三个目标上均成立。结合 `engine.py:1477–1504,1661–1665` 可解释被列为未到达的现象，即使普通参数已走过该分支，增加相同场景回归行也不会让那个插桩路径取得场景结果。

**建议给 R3 的逐项说明**。五个点均已有到达和答案可变的证据，保持现有语义测试与规则行，无须为追平旧传感器诊断另造回归行。独立普通测试和新脚本的进程内观察用于解释覆盖，不替代 D3。修订 3.1 的旧计数 0 尚未被此工作重测。此次没有运行公开仓库的 `check --all` 或 `--deep`，没有打开旧实验的未交接材料，也没有取得旧五条发出记录的逐字原文。后续须按已有配对程序在同一确切版本上运行 D3，用有完整意图与原生状态的保存收据验证没有独有的实质发现，再据此决定 R3。若正式回放的实际未到达记录超出这五个表达式，应逐条另核。

现有普通参数 15 组（路径 8、文档引用 7）。脚本、测试直接结果、源哈希和受控反例证据均在本目录。未开始新缓存范围对照或发布验收。
