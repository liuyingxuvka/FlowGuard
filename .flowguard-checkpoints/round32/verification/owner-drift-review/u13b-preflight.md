# U13b 顺序开工前核对

核对基点是已验收的 `4ce046a2`，U13a 未落入该基点。依据是 PLAN-rev3 §2.3、§4、§6、§9，3.2 P6、3.6 X1，加上公开交接证据 `证据/expb-result.json` 的 X1 摘要。旧 PLAN U4/U13b 仅在相容部分沿用。未访问真实项目，未重做厂商触达实验，未运行测试或计时。

## 强制内容

- X1 已完成，P6 命中。发布单条 Claude Code 提示。X1 的正式结论来自文档：默认模式下有 Claude 专用说明文件时，Claude Code 需要通过导入读共享 AGENTS.md。已发布的本地试验因位置在会话临时目录而无效，不能说成实机证明。结论限定为已记录的工具及模式，不能推广到所有厂商或设置。
- 在 `init`、`show AGENTS.md` 和简报 I 栏共用同一个判定与文案。简报仅在该项目存在有效 `every_task` 规则时评估，复用一行配额及现有 `(+N more: …)`。保留 `init` 和 `show AGENTS.md` 无此规则时的显式查询提醒。 `show CLAUDE.md`、`docs`、静态及项目测试日常报告不增此提示。提醒不影响退出码，也不加入 U13a 的漂移事实。
- 典型正例是根目录存在可读的普通 `CLAUDE.md`，而已读的有效指令中没有导入当前项目根的 `AGENTS.md`。提醒可说 `Claude Code may skip AGENTS.md here unless its project instructions import it with @AGENTS.md`。不用指示 `init` 能写导入。即使 `CLAUDE.md` 持有可续刷的旧七条 FlowGuard 块，它也未因此导入 every-task 区。
- 保持已验收写入清单：只写共享根 AGENTS 的新增 owner 区，可刷新普通根 CLAUDE 预存旧块。U13b 自己只读。旧 G1 新增两个区、G2/G3、厂商列表、扫描祖先或个人目录、让主人跑探针皆已取消。只有已有旧块的刷新才能进入旧的预览写入名单。用户手动调整导入仍需遵守已有协作授权。

## 识别边界

| 场景 | 计划已定或建议的判断 |
| --- | --- |
| 根 `CLAUDE.md` 有实际 `@AGENTS.md` 导入 | 必须无提示。识别完整路径词，`@AGENTS.md.backup`、邮箱式前缀和文件名片段不能抵消提示 |
| `@AGENTS.md` 在反引号示例或反引号／波浪号围栏内 | 必须仍有提示。复用 `docs._outside_code`。它不会过滤所有四空格／Tab 代码块，如扩展识别加入相同反例 |
| 一个文件同时有两次真实导入或一处示例加一处真实导入 | 是一个有效导入事实，不增加行数。有触发和非触发的文件组合也最多一条提示 |
| 无 `every_task` 规则或无 Claude 专用文件 | 前者仅在简报静默，且跳过新读。后者无提醒。规则仍未写入与 Claude 未导入是不同判断，由 U13a 与 U13b 分别处理 |
| `.claude/CLAUDE.md` | X1 明列是影响默认行为的存在条件，旧 G1 也访问此名。可安全包含这个固定路径的只读判断，不能写它。已发摘要只明确字面 `@AGENTS.md`，未给两文件同存加载顺序或相对路径语法实证。若同时支持相对导入，应按所在文件目录规范化：根 `@./AGENTS.md` 和子目录 `@../AGENTS.md` 指根目标，子目录裸 `@AGENTS.md` 不能仅因同名而声称导入了根文件。先明确其假设，勿在输出保证厂商加载 |
| 仅 `CLAUDE.local.md` | X1 把它列入存在条件，Rev3.6 对实现的短语是「没有导入的 CLAUDE.md」，原 G1 也没包含 local-only。把 local-only 视为可选保守兼容，若做也只做不指定写入目标的同一提醒。若没有可靠加载顺序，宜别拿另一个文件里同名文本断言共享规则已经覆盖 |
| 文件或父目录的链接解析到项目外 | 不能读内容、接受其导入、预览或建议改外部目标。建议将不安全源当未知，避免新退出或泄露绝对路径。同项目内链接的导入是否承认是可选兼容，必须继续守 U12b 的写保护。Windows 模拟 mode 120000 文本不算实际导入证据 |
| 绝对路径、向上越界、注释或没闭合的复杂标记 | 不用尝试读取目标。只验证所表达的目标确实是当前项目共享文件。方案没有要求扩展语法或递归解释第三方导入 |

## 落点与读量

- `flowguard/intent/cli.py:188 _brief` 已有从 `catalog(cfg)` 得到的规则（约 :198）、:232 已有 `_stale_rules(cfg)`，随后汇总 `instructions` 并给 `brief_layout`。等 U13a 接受后，从它现有的共享读取处接 U13b，确保只 append 到 I，不新增简报旁路或静态检查来源。
- :4428 `_stale_rules` 已逐个读 `RULES_FILES`（:4301，根 AGENTS 和 CLAUDE）并判断旧块。:4401 `_partial_installation` 在无 [tool.flowguard] 时也可能重复读。两处用 `_rules_text`，它在 :4361 只看 `is_file` 后就打开，未收紧到 cfg.root。复用这次读取或其已校验结果时要补内容读取的根界限，不要单独再打开根 CLAUDE。对 repo 外软链，要验证连旧读取都没有把内容带给简报。不要为日常探测引入 `docs.write_guard` 的 Git index 全扫描。先确认现有 U13a 解码结果能共用。
- :4412 `_show_init_preview` 调 :4474 `init(preview=True, owner_advisory=name == 'AGENTS.md')`。新提醒采用同一显示门，保留 `show CLAUDE.md` 的旧预览作用。根 CLAUDE 若已有可写旧块，`init` 后段已经通过写保护读取，此处可共用可见结果。数据来源继续用已有 UTF-8/UTF-16 BOM 解码。
- U6a 第 4 行现成测试是 `tests/intent_engine/test_not_heavier.py::test_static_check_and_new_task_read_within_reference`。`check --static` 和 `new-task` 同夹具的项目读取次数不得超过 v7；有 every-task 或 owner 标记的场景只加 6。现有夹具不证明双 vendor 最坏边界，可用同一计数工具附加有／无 every-task＋根、子路径的合成对照。无 active every_task 时不新增 vendor 打开，活跃时每个固定候选至多一次并复用根 CLAUDE 已有读取，禁额外构图及 Git inventory。静态输出无需引入此判定。

最小真实 CLI 验收：缺导入／完整导入／示例假导入／重复导入、无 every-task 的简报与显式命令、中性无厂商文件、越界链接与根/子目录导入指向、已有旧块仍只按旧策略刷新。对照 `show AGENTS.md` 整树保持。缺导入与 U13a 漂移同时存在时，简报仍在一行配额内并保留查阅入口。单元边界内不需要访问互联网或重测 X1。
