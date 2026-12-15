# 独立副本中的自用与查阅复核

Codex。以下为候选恢复记录，正式验收未完成。按上一份恢复材料应用到边界查询修订树 a48f2705b0b9bc26d45610d818fabbad41331ad4 后，依次用 git apply --index --unidiff-zero 应用各补丁。每步都核对 git write-tree。

1. 应用 webroute/draft2.patch，再应用 webroute/observation-v2.patch，得到 d50564f656a00a3c96e62bc5b5fbef46c52bad3b。受影响用例首轮中，一个方法的名称只在运行明细里出现，却被判成有行为差异。定向复跑不改测试便能通过，原断言受记录顺序影响。补丁核对完整原始问题清单、结尾和明细行对应的真实记录，仍逐行排除其他任何位置的误报。只涉及测试。初稿经独立复核，新稿以项目已有的精确报告入口读取。待定向复验和整仓验证。
2. 再应用 returns/return-v2.patch，得到 68ab219b79bf64898fd951de339bad255e777fb4。两种应用顺序的树已核对相同。
3. 再应用 adopt/adopt-v1.backup，得到 5c4a77757dbf105f45c27bd13d92bdf99310fa91。只在独立副本准备。外部虚拟环境执行 python -m flowguard new-task -，再运行 python -m pytest -q --tb=short tests/intent_engine/test_catalog.py::test_the_repository_keeps_its_rules_in_force_each_quoting_stored_owner_words，先失败，修正后 1 个通过。用 python -m flowguard show --last --full 逐项核对。两条长期规则扩展到每次任务，两条新增，三个声明连回决定。七处均为 recorded，合并成一行，五处测试名称只作查阅，不宣称验证，不产生放宽记录。所有者区四条规则、七行、1045 字节。静态独立复核未见阻断问题，尚待完整测试。
