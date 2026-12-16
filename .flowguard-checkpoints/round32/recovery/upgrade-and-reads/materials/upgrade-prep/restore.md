从 34d37e37fdbc68a98c6e68b10531beb728a97d67 开始，先核对恢复点所带的已暂存改动和 observer-latest/restore-v3.tree，它们代表同一份修正。此后按如下顺序恢复需要的草稿，每项先核对原树，独立检查后才能签收。已经在工作分支提交的部分不要重放。
1. readpath/draft2.patch 用 git apply --index，核对 draft2.tree。这份代码含两个跨平台修正。第一处守住跨平台文件读取上限，第二处让并发测试记录各有自己的文件。
2. webroute、returns、adopt 依次使用 git apply --unidiff-zero --index 应用各自的 after-win-u0.patch，核对对应的 after-win.tree。
3. upgrade-prep/upgrade-draft-u0.patch 同样使用 --unidiff-zero。注意这是中间稿，含两项的文档、示例和回归测试，实际提交要分开。说明文件仍须按最后冻结状态更新，复核实测结果和发布日期。guide-prep/reference.md、upgrade-prep/skill-candidate.md 为独立草稿。
正式报告在交接仓库。仅该报告和工作分支中有完整验收的部分计入进度。本恢复点不是发布提交。
