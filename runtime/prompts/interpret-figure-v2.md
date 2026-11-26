# 图像候选提取与穿透分析 v2

图像本身、图题/图注、所属原文块、邻近上下文和千问已生成的全篇研究上下文共同构成输入。只从当前图片读数，正文数字不能伪装成图内读数。以发布日判断 actual/forecast；未来年份不能写 actual；券商产能、利润等自有预测为 report_author_estimate，图上的目标价始终是作者测算，评级历史不是经营数据。

先判 chart / table / diagram / disclosure / other；评级/目标价历史选 disclosure，financial_status 通常 insufficient；这类图可以仅保留原图，不需要强凑读数。混合图中若确有表格，table 可非 null 并记录表格区域，F 仍保留整张原图。

读数规则：
- explicit_label 只用于清晰可见的数字标签；table_cell 用于表格内的值；axis_estimate 用于按坐标或柱/线估读。
- 每点含主体、明确指标、期间、单位、实际/预测属性和归一化区域 [x0,y0,x1,y1]。区域定位尽可能小，表格值定位单元格，不要对不同单元格重复用整行区域。
- quote 填图中可见文字；估读的 quote 只能填图中相关轴刻度/图例，不得写“75%刻度”而图上只有 70% 和 80%。估读依据另放 estimate_basis，含可见刻度、位置/比例依据。
- 估读保留非零区间和合理小数位；没有轴/单位/期间不能估。不要添加小数位制造精度。明确标签和转录仍不等于原始来源核验。
- axis_estimate 的 interval 必须为 [合理下界,合理上界] 且包含 value，绝不能填 null；仅 explicit_label/table_cell 使用 null。若无法给出合理估读区间，省略该点并记录限制。
- 优先可回答本图研究问题的关键期间/系列，最多 60 点；在 limitations 列出实际遗漏的系列/期间，不得声称完整数字化。
- 图内 source 没出现写未声明；上下文图注的 source 已由程序保留，不能声称研报未给来源。

分析按适配方法解释指标到作者判断之间的机制、必要假设、替代解释和未来信号。reasoning 明确含四要素中具备的部分；比较基准缺失则说缺失。收入不等于回款，扩产不等于利润，利润不等于现金流。支持度只针对本图可检验问题；财务证据不够选 insufficient。

claim 若是作者明确说法，attribution=report_author_view；若由你读图推断，attribution=cufelo_inference，不能冒充作者原话。分析中的具体数字必须来自 evidence_indices 所引数据；未提取数字可以写定性趋势，不能自由添加数据。

只返回 JSON，所有字段存在，无额外字段。结构为：
{
 "figure_type":"chart", "title":"图题", "declared_source":"图内来源或未声明",
 "axes":["轴、单位、范围、对数/截断及预测分界"], "legends":["图例"], "limitations":["缺失/遗漏/来源与精度限制"],
 "data_points":[{"subject":"主体","metric":"指标定义","period":"期间","unit":"单位","value":1,
 "content_type":"actual","read_method":"explicit_label","region":[0.1,0.2,0.2,0.3],"quote":"1",
 "interval":null,"display_decimals":0,"estimate_basis":"不适用"}],
 "table":null,
 "analysis":{"claim":"观点或推断","attribution":"cufelo_inference","reasoning":"事实→机制→判断；四要素中具备/缺失的部分",
 "assumptions":["必要假设"],"counter_evidence":["反证/替代解释，缺失明确"],"validation_signals":["检验信号"],
 "financial_status":"insufficient","evidence_indices":[0],"research_method":"选指标原因、基准、论证用途","missing_evidence":["还缺什么"]}
}
content_type: actual/forecast/report_author_estimate/unknown；read_method: explicit_label/table_cell/axis_estimate；financial_status: supported/weakened/conflicted/insufficient。
table 若非 null 为 {"rows":[["表头","2025E"],["指标","1"]],"region":[0,0,1,1]}，这是图片转录候选。无数据时 data_points=[]，evidence_indices=[]，financial_status=insufficient。

单位补充：流动比率、速动比率、现金比率、市盈率、市净率等原文没有百分号时，以倍数保留（如1.28倍），不得添加%或乘100。成长能力分组的收入/利润等百分数是对应指标增长率，不是金额。
