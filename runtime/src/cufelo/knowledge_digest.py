"""Host-authored concise library reading view; original evidence stays intact."""
import hashlib
import html
import json
import re
import uuid
from pathlib import Path
from .gateway import completion, parse_content
from .storage import write_json
from .progress import emit


def fingerprint(state):
    return hashlib.sha256(json.dumps({k:state.get(k,[]) for k in ('reports','views','changes','figure_evidence')},ensure_ascii=False,sort_keys=True).encode()).hexdigest()


def valid_digest(state):
    digest=state.get('reading_digest',{})
    return digest if digest.get('fingerprint')==fingerprint(state) else None


def consolidate(target,state,config):
    from .library_figures import prepare_figures
    prepare_figures(target,state,config)
    latest=state['reports'][-1]['id'] if len(state['reports'])>1 else None
    from .knowledge_support import catalog,prompt_items
    items,views=catalog(target,state)
    evidence={}
    for view in views:
        for source in view['sources']:
            evidence[source['ref']]=source
            source['latest']=source['report']==latest
            source['kind']=next((c.get('kind') for c in state.get('changes',[]) if c.get('report')==source['report'] and c.get('index')==source.get('claim_index')),None)
        view['sources']=[{k:s.get(k) for k in ('ref','broker','date','latest','kind','content')} for s in view['sources']]
    prompt=(Path(__file__).resolve().parents[2]/'prompts/knowledge-reading-v2.md').read_text(encoding='utf-8')
    emit('knowledge-condense',phase='working',detail='DSH DeepSeek正在合并相似内容，每个观点压缩为一段')
    response,_=completion(config,prompt,user_text=json.dumps({'topic':state['topic'],'views':views,'evidence_catalog':prompt_items(items)},ensure_ascii=False))
    run=Path(target)/'.research-runs'/('digest-'+uuid.uuid4().hex+'.json')
    record={'input_fingerprint':fingerprint(state),'raw_response':response,'status':'received'}
    write_json(run,record)
    try:
        groups=parse_content(response)['groups']
        ids=[v['id'] for v in state['views']]
        actual=[vid for g in groups for vid in g['view_ids']]
        if sorted(actual)!=sorted(ids):raise ValueError('精简答复未完整且唯一覆盖已有观点')
        by_id={v['id']:v for v in state['views']}
        for group in groups:
            allowed_refs={f"{vid}:{i}" for vid in group['view_ids'] for i,_ in enumerate(by_id[vid]['sources'])}
            if not group['refs'] or not set(group['refs'])<=allowed_refs:raise ValueError('精简答复引用了无关来源')
            if any(not isinstance(group.get(k),str) for k in ('title','base','added')):raise ValueError('精简答复文字字段无效')
            if not (group['base'].strip() or group['added'].strip()):raise ValueError('精简答复为空')
            from .knowledge_support import TOKEN
            available={key for key,item in items.items() if set(item['refs']).intersection(group['refs'])}
            tokens=TOKEN.findall(group['base']+' '+group['added'])
            if not set(tokens)<=available:raise ValueError('正文引用了未绑定的数据或图表')
            if any(key.startswith('E') for key in available) and not any(key.startswith('E') for key in tokens):
                raise ValueError('有可用数据的观点缺少正文数据支撑')
            if '[[' in group['base']+group['added']:raise ValueError('正文须使用证据编号绑定链接')
            for selection in group.setdefault('evidence',[]):
                key=selection['id']
                if key not in available or items[key]['kind'] not in ('T','F'):raise ValueError('图表依据未绑定到本观点')
                if not isinstance(selection.get('purpose'),str) or not selection['purpose'].strip():raise ValueError('图表缺少论证用途')
                if selection.get('title') and not isinstance(selection['title'],str):raise ValueError('图表标题无效')
                if not set(TOKEN.findall(selection['purpose']))<=available:raise ValueError('图表说明引用无关证据')
                if items[key]['kind']=='T':
                    # Homepage links to the complete original table; model row hints are optional.
                    selection['rows']=sorted({i for i in selection.get('rows',[]) if isinstance(i,int) and 0<i<len(items[key]['rows'])})
            if group['added'] and not any(evidence[ref]['report']==latest for ref in group['refs']):raise ValueError('新增文字缺少最新研报来源')
            group['title']=' '.join(group['title'].split())
            for field in ('base','added'):
                group[field]='\n\n'.join(' '.join(p.split()) for p in re.split(r'\n\s*\n',group[field]) if p.strip())
            group.setdefault('chart_unavailable','' if group['evidence'] else '输入资料中未选择与该观点直接相关的图表')
        state['reading_digest']={'version':2,'fingerprint':fingerprint(state),'groups':groups,'catalog':items,'run':run.relative_to(target).as_posix()}
        record.update(status='accepted',groups=groups)
        write_json(run,record)
        return {'groups':len(groups),'original_views':len(ids),'model_run':run.relative_to(target).as_posix()}
    except Exception as exc:
        record.update(status='rejected',error=str(exc));write_json(run,record);raise


def reading_views(state):
    digest=valid_digest(state)
    if not digest:return state['views']
    by_id={v['id']:v for v in state['views']}
    return [{'id':g['view_ids'][0],'title':g['title'],'sources':[s for vid in g['view_ids'] for s in by_id[vid]['sources']],
             'digest':g} for g in digest['groups']]


def paragraph(group,items=None):
    # Native Markdown keeps Wiki links clickable in Obsidian.
    from .knowledge_support import bind
    base=bind(group['base'],items) if items is not None else group['base']
    added=bind(group['added'],items) if items is not None else group['added']
    text=base+('\n\n'+'\n\n'.join('=='+p+'==' for p in added.split('\n\n')) if added else '')
    if items is not None:
        from .knowledge_support import TOKEN
        cited=set(TOKEN.findall(group['base']+' '+group['added']))
        for selection in group.get('evidence',[]):
            if selection['id'] not in cited:
                item=items[selection['id']]
                label=selection.get('title') or item['label']
                text+='\n\n[['+item['path']+'|'+label+']]：'+bind(selection['purpose'],items)
    return text
