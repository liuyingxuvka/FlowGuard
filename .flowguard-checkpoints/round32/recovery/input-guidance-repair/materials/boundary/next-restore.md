# 恢复补充，Codex

以验证分支的 b4c80c4eb58ef66caf6636f2d503919e1f86de63 或本次 staged.patch 复原，先核对 git write-tree。以下仅供接续开发，未签收。不在主分支开发。早一份的恢复顺序仅适用于其自身确切的基线。请勿将早先的无上下文补丁混用于其他树，因为纯插入可能落在错误的函数内。

本次起点 8f7fa315ac980f41a6c1040b3f49875d57eb9966 已有运行明细与问题清单分开的断言。原有用例 test_a_rule_or_flow_view_and_a_python_rule_home_begin_with_what_concerns_them 实测失败，因为查阅边界的提示与副本列表用了相同的开头。原始断言保留，现以 Input limits for 提示覆盖边界，并加强了提示本身的测试。与 test_only_asking_for_a_copy_group_explains_which_boundaries_to_supply 一起运行 python -m pytest -q --tb=short，复现 1 个失败，改后 2 个通过。独立静态复查无阻塞项。

每个阶段仅在上一项验收提交后开展。外部环境启动新任务，依次在上一项确切树上执行以下命令。每项核对 git write-tree，必须与对应的 safe-next.tree 相同，再做测试与整仓复核。

1. git apply --index --unidiff-zero webroute/from-current.backup ，结果 b40c306a996b9818a9dc46a6acf398fa624e9375
2. git apply --index returns/from-current.backup ，结果 20380b4b8092652aa09ce950ab55067278c52906
3. git apply --index adopt/from-current.backup ，结果 a0c9acea6473ee094f0478daf6f4bb429721cc17

已在另一份临时索引逐一应用，三棵树都与原隔离副本加前置修正后独立重建的内容相同。
