继续自 c28938367298afc34b7b3a1ff66e6f0bf9722fd6。不再使用早期 upgrade-draft-u0.patch。
第一步只用 git apply --unidiff-zero --index 应用 upgrade/restore3.patch 并核对 upgrade/tree3。升级说明、版本记录、读入真实固定字节及查回决定的联测。按实际发版日期调整版本记录。版本号和安装命令留到发版改。
下一项以刚核对的树为起点。应用 guide/runtime5.patch（同一命令），并从 preview 复制两份 README和 docs/intent-guide.md 到工作树，从 guide/skill 把两份公开技能文档放进 .agents/skills/flowguard，openai.yaml 放到其 agents 目录，暂存后核对 guide/tree5。
仅为前期草稿和子集验证。正式验收与单元提交按实施清单执行。
