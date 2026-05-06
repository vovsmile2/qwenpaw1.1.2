# 文档索引（Hermes 自动沉淀技能 · 扩展包方案）

本目录存放 **当前仓库实际落地改动** 的汇报材料，结构与 `reference/` 下《任务汇报-Hermes自动沉淀技能-修改清单.md》一致：**汇总 → 文件列表 → 完整 unified diff**。

| 文件 | 说明 |
|------|------|
| [hermes-auto-skill/修改清单.md](./hermes-auto-skill/修改清单.md) | 变更汇总、逐文件行数、`reference` 两篇文档的对照关系、最小侵入摘要、回退方式 |
| [hermes-auto-skill/完整diff.patch](./hermes-auto-skill/完整diff.patch) | **两章节**：① 既有文件的完整 unified diff；② 新增文件仅路径列表（不展开全文） |

`reference/` 中的 patch 与清单对应的是 **另一套接线**（直接改 `react_agent.py`、`hermes_auto_skill/` 顶层目录、含 Console 等）；请以 **`doc/hermes-auto-skill/`** 为准查看扩展包方案的实际差异。
