"""Publication checks run inside the plugin, not as a Codex-only acceptance step."""
import re
from pathlib import Path
from .knowledge_support import TOKEN
from .reader_selection import targets
from .storage import write_json


def check_reading(root,state):
    root=Path(root);digest=state.get('reading_digest',{})
    if digest.get('version')!=2:return
    md=(root/'首页.md').read_text(encoding='utf-8')
    page=(root/'首页.html').read_text(encoding='utf-8') if not state.get('obsidian_only') else ''
    issues=[];groups=[]
    if re.search(r'<(?:span|table)\b|^\s*\|',md,re.M|re.I):issues.append('首页含HTML包装或数据表格')
    if '本段数据与出处' in md or '> [!最新加入]' in md:issues.append('首页含独立数据或新增栏目')
    if md.count('==')%2:issues.append('新增文字标记未闭合')
    for group in digest['groups']:
        keys=list(dict.fromkeys(TOKEN.findall(group['base']+' '+group['added'])))
        for key in keys:
            item=digest['catalog'][key]
            if '[['+item['path']+'|'+item['label']+']]' not in md:issues.append('正文引用未生成：'+key)
        for selection in group.get('evidence',[]):
            if not selection['purpose'].strip():issues.append('图表缺少用途：'+selection['id'])
            item=digest['catalog'][selection['id']]
            if '[['+item['path']+'|' not in md:issues.append('所选图表入口未展示：'+selection['id'])
        groups.append({'title':group['title'],'data_refs':[k for k in keys if k.startswith('E')],
                       'chart_refs':[x['id'] for x in group.get('evidence',[])],'added':bool(group['added'])})
    if TOKEN.search(md):issues.append('页面残留未替换的证据编号')
    if '&lt;span class=' in page:issues.append('新增标记未正常渲染')
    for dest in targets(md):
        name=dest.split('#',1)[0]
        if not name:continue
        path=(root/name).resolve()
        if not path.is_relative_to(root.resolve()):issues.append('页面链接超出知识库：'+name);continue
        if not path.is_file() and not Path(str(path)+'.md').is_file():issues.append('页面引用缺失：'+name)
    record={'status':'passed' if not issues else 'failed','groups':groups,'issues':issues}
    write_json(root/'.research-cache/reading-checks.json',record)
    if issues:raise ValueError('阅读页检查未通过：'+'；'.join(issues))
