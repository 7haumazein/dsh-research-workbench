"""Small structured progress events; never include prompts, credentials or model output."""
import json
import time
from contextvars import ContextVar
OBSERVER=ContextVar('progress_observer',default=None)
LOCAL=ContextVar('progress_state',default=None)

LABELS={'audit-report':'逐页核查正文与原表','plan-report':'阅读全文与研究脉络','vision':'识别研报图片与图表',
        'extract-text-facts':'提取正文和表格数据','synthesize-report':'整理核心判断与证据',
        'label-source-links':'生成原文链接名称','link-report-numbers':'绑定正文数字与原文证据','summarize-home':'生成首页一句话图解','explain-evidence':'解释原图与数据',
        'semantic-check':'检查数据口径','search':'查找数据来源','verify-sources':'核对关键数据与原始来源','export':'导出网页与知识包'}
LABELS.update({'knowledge-merge':'辨析知识增量','knowledge-condense':'合并精简观点并保留证据','knowledge-publish':'保存知识库','pdf-convert':'转换PDF研报'})
_state={}


def emit(stage=None, **fields):
    global _state
    state=LOCAL.get()
    if state is None:state={};LOCAL.set(state)
    if stage is not None:
        state.clear()
        state.update(stage=stage,title=LABELS.get(stage,stage),stage_started_at=time.time())
    state.update(fields,updated_at=time.time())
    if OBSERVER.get():OBSERVER.get()(dict(state))
    print('CUFELO_PROGRESS '+json.dumps(state,ensure_ascii=False),flush=True)
