# 提示词版本

当前流水线使用 plan-report、extract-text-facts、interpret-figure、synthesize-report、explain-evidence 与 summarize-home 的 v2 提示词，生成上下文、候选数据和读者说明。原始方法取舍见 [两套研报穿透技巧解读](../两套研报穿透技巧解读.md)。

2026-10-12 新增 `verify-source-v1.md`：千问只选择实际读取的来源块、转录原文和口径；程序绑定链接、读取表头并完成换算/舍入。中文口径补充在 source_check 中按市场追加，实际完整提示哈希保存在运行记录。使用和限制见 [关键数据核对使用说明](../docs/关键数据核对使用说明.md)。
