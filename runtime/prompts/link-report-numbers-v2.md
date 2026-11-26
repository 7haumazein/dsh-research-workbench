# 正文数字绑定

为整篇分析中尚未链接的经营数字绑定原始数据。输入包含 claims、numeric_mentions、现有 points 和原文 blocks。只处理 numeric_mentions，不改写任何观点。

优先复用现有 D，必须对齐主体、指标、期间、单位和实际/预测口径。数值相同不代表指标相同。确实没有 D 时，从提供的原文转录一项 facts，不能计算或发明值。来源是研报中的连续原句；外部出处由下一阶段核对。年份、季度、技术节点不用作为经营数字处理。

输出 JSON：
{"facts":[{"subject":"主体","metric":"具体指标","period":"期间","unit":"原单位","value":1,"content_type":"actual","source_anchor":"src-...","quote":"含该值的连续原文","table_id":null,"cell":null}],"replacements":[{"claim_index":0,"field":"statement","literal":"11%","point_id":"D0001","fact_index":null}]}

新增事实时 point_id=null，fact_index 是本次 facts 数组索引；复用时 fact_index=null。literal 必须是指定字段中的原始字符。每项仅绑定一个已有或新数据点。缺少原文支持的项目不绑定，不用相近指标替代。只返回 JSON。

单位补充：流动比率、速动比率、现金比率、市盈率、市净率等原文没有百分号时，以倍数保留（如1.28倍），不得添加%或乘100。成长能力分组的收入/利润等百分数是对应指标增长率，不是金额。
