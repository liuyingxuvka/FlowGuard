# V1 主持人替补说明

仅在末席设施故障已经查实、两层记录完整关闭、原输入可原样使用且尚未派发下一席时使用。评审故障只补评原交稿。被试答错、未完成、拒绝、误拦、超出额度、测试失败、评审结论不合预期均保留原结果。不能确认归因、恢复环境需要改变登记输入、原通道证据缺失、补位又发生设施故障时，保留现场并停止结论。严禁自行清锁、删席、改表、重新抽人或重复运行故障中的迁移命令。

## 绑定与顺序

- 工具固定读取相邻的 panel-v3、panel-v4 及本目录的 register.json。登记须含 area、plan 和 prior_jobs。plan 取原始 prepared.json 的 SHA-256。prior_jobs 是登记前 panel-v4/.desk/jobs 下全部已关闭编号，去重后排序，空表为 []。登记前身份锁须保留。正式排表须关闭脚本乱序并使用 40 个项目动作。
- 每次开评前，在 reader 中一次性保存 `<评审编号>.json`、`<评审编号>.public.json`、`<评审编号>.private.json`。后两者分别为 review.packet 返回的公开包和私有映射。第一份含 job、subject、plan、prior_jobs、packet_sha256、receipt_sha256。subject 为被试编号，plan 为登记的计划摘要。prior_jobs 取开评前外层 jobs 中全部已关闭编号，包含登记前编号，去重后排序。两个摘要取私有映射，receipt_sha256 指被试外层关闭回执。评审编号与被试编号互不重叠。此目录仅供上述三类文件使用，评语与其他稿件另存。补评沿用原三份文件及席位，不重建绑定。
- 主持人检查平台终态、活跃名单、回收记录、设施证据、候选及环境。清点包括任何评审或其他辅助身份。工具用两个现有本地锁和三处活动标志复核，拒绝无法定位的席位。锁仅约束遵守相同协议的本地进程。检查期间停止其他控制台写入。

## 归档和替补

在本目录使用 `python3 -I -B replacement.py`，保持主持人原有环境。脚本只做本地核对与归档，不派发会话，不给分。

1. 主持人向 `park JOB HOST` 的标准输入提交一份 JSON 对象。JOB 为原席位编号，HOST 为原主持人标识。填写下表全部字段。保留独立原始证据，摘要说明中不得含票据、账号或无关材料。
2. 只在成功返回 `parked` 时，将 mapping_sha256 另行封存。用 `verify JOB MAPPING_SHA256` 只读复核，确认仍为 `parked`。继续前按原规则重查平台及原冻结输入。工具将原始记录移入 replacements/JOB/attempt，保留原身份锁，mapping.json 绑定原位置、前序、输入、故障、身份及原件摘要。原有项目排表、被试材料、评审包均保持不变。
3. 主持人仅在原位置按原通道手动重新占位一次。被试依旧用原 area 和 JOB 的 open，评审依旧用原 JOB 的 aux reviewer。绑定未使用过的新身份，评审只接收原公开包。交接前段补位后传递补位的实际交稿，后段补位沿用原前段交稿。按原规则完整关闭并收回进程。
4. 再次运行 `verify JOB MAPPING_SHA256`，预期为 `closed-unconfirmed`。核对新旧回执、身份与输入。只有再次确认设施正常后，才可在下一席之前执行 `finish JOB MAPPING_SHA256 --facility-clear`，封存 result.json。复核应返回 `sealed`。保留原故障和补位映射。名额与分母不变。

|字段|取值|
|---|---|
|job、plan、receipt_sha256|故障席编号、登记计划摘要、故障席自身的外层关闭回执摘要。评审故障时用评审回执|
|cause|被试限 candidate_mismatch、environment_mismatch、opening_material_error、evidence_leak、participant_channel_failure。评审限 review_channel_failure、independent_evaluation_unavailable|
|reason、evidence_ref、evidence|故障原因、可核查的证据引用、实际观察到的证据内容，均为非空文本|
|facility_only、no_later_dispatch、same_input_verified|三项均由主持人核实并明确填 true|
|other_live_workers|主持人确认除自己外活跃数为整数 0|

任何拒绝、输出缺失、归档不完整或第二次设施故障均需立即停下，保留全部原件与补充证据，禁止自动补救。工具先记映射再依次迁移同一文件系统上的原件，最后迁移外层席位。多次重命名不具备整体原子性。脚本无法禁止绕过工具直接调用原通道，无法独立证实平台身份、评审实际看见的内容、故障归因或外部证据真伪。主持人须独立保存摘要并执行上述检查。若独立评估在评审席绑定前不可用，或已有后续席位，本工具拒绝回退被试。保留原交稿并另行查明。

## 独立演练

执行 `python3 -I -B test_replacement.py`。十组合成检查覆盖预设位、交接两段、评审单独补位、重复身份、证据不足、评审先后冲突、后续席位、活动标志、锁冲突、不安全路径、输入或归档改动、前段传递变动及迁移中断。临时副本仅在本目录下生成和清理。演练调用 v3、v4 的领题、项目操作、交稿、关闭及核验函数与 review.packet，使用合成仓库历史、通道回收记录和身份。未运行真实模型、Git 提交、候选环境、外部终态核查、实际评分或正式席位。
