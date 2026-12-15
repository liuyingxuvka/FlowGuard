# GW10 文档引文与自动编号的独立复核

以 README 中两份公开提交为准。这次复核仅修正两版共有的引文分类和存档命令写法。原始清单、首批三份 JSON 和回执都保留。原始比较程序和完整分类仍待核对，本次不判分。

| 同一口径比较 | 7.0 | 候选 | 增减 |
|---|---:|---:|---:|
| 沿用旧稿，引用来源 | 7 | 7 | 0 |
| 沿用旧稿，独立写法 | 51 | 52 | +1 |
| 沿用旧稿，写法加控制项 | 75 | 72 | −3 |
| 按独立解读分列，引用来源 | 8 | 8 | 0 |
| 按独立解读分列，独立写法 | 52 | 53 | +1 |
| 按独立解读分列，写法加控制项 | 76 | 73 | −3 |
| 两种口径的控制项 | 24 | 20 | −4 |

旧稿说明将独立解释的语法变体分别计数，同一写法允许的不同拼写或参数组合只计一次。两版原先都把 `source.document` 合并为一个条目。建议各拆成下列两项。真实输入的差异可以通过同一句引文判断。若授权文档中只有 `Members  pay less.`（两个空格），引用 `doc spec.md "Members pay less."`（一个空格）时，SDK 直接引文可以匹配，严格引文不能。此例据源码推导，未执行产品。

- `source.document.sdk` 只描述 SDK 直接写入的文档引文。按 shell 分词，要求三个词且引文非空。`doc spec.md:12 'two words'` 可将行号单独取出，匹配时折叠空白，也允许用 `...` 省略中间文字。行号不替代引文，也不限制在该行匹配。
- `source.document.catalog` 用于规则表和已知事项表。路径为一个不含空白的词，双引号内的文本直接读取。数字后缀仍属于路径。只统一换行，按字面查找子串，三个点也按字面处理。SDK 的 `rule.ID` 仍按规则表的严格语义解析。两张表公用同一语法，合计一项。直接写入的普通请求引文和 picked 引文在 SDK 和表中都标记为严格，沿用各自已有的条目。

两个版本行号依次为旧版和候选。见 `flowguard/intent/sources.py` 的 `DOC_FORM` 第 38、41 行，严格构造第 50、53 行，shell 分词第 122、125 行，匹配分支第 746、870 行。匹配器在 `flowguard/map/requests.py` 第 728、729 行与第 744、745 行。既有测试线索见 `tests/intent_engine/test_sources_strict.py` 第 67–90、121–127、155–158 行。

## 自动编号

两版均接受 `req add FILE [--id ID]`。旧稿把带编号的示例写成了必选形式。两版 `flowguard/intent/cli.py` 第 4662–4663、5318–5319 行都要求文件参数，未要求编号。普通原话和选择存档都会透传该值。省略时 `flowguard/map/requests.py` 第 134–144 行按 UTC 日期和摘要前缀自动生成编号，遇到占用会延长前缀或报错。见两版 `tests/test_requests.py` 第 159–165 行。编号来源不改变存档语义，存档写法仍为五项。GW8 仍计入公开选项 `--id`，按拼写去重后公开选项仍为 20 到 19。

## 文件与复核

- `forms_70.independent.draft.json`、`forms_80.independent.draft.json` 是独立口径的完整清单。两条新引文都有 `previous_id`。旧稿口径的 7.0 清单位于 `proof/weight`，对应候选是本目录的 `forms_80.draft.json`。
- `review.draft.json` 提供两种计数、净变化、原稿摘要与两版源码证据行。全部为未签认草稿。
- `review.py` 先逐字节复算首轮三份清单，再检查上述语法树节点，分别修正两份副本并确认两版之间的增删项未变。节点匹配只核验指定表达式，不证明运行行为。
- `review_controls.py` 包含原七项和四项新增合成检查，覆盖双侧一致拆分、范围异常、编号必填变化及匹配器证据缺失或重复。回执 04 为独立稿生成，05 为十一项合成检查，06 为六份 JSON 的逐字节复算，均正常退出。没有运行产品或其测试。

在含 `env.sh` 的工作根目录复算，复跑时另取未使用的回执名。若需再生成独立稿，给 `review.py` 加 `--write`。它不会覆盖首轮清单。

```bash
source env.sh
python -B -I tools/reap-processes.py --receipt audit/weight-prep/07-review-controls.receipt -- python -I -B audit/weight-prep/review_controls.py
python -B -I tools/reap-processes.py --receipt audit/weight-prep/08-review-recompute.receipt -- python -I -B audit/weight-prep/review.py
```
