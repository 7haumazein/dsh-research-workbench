"""Deterministic viewpoint contribution metrics from saved host decisions."""
import json
from collections import Counter


def statistics(state):
    from .knowledge_digest import reading_views
    owners = [{s['report'] for s in v['sources']} for v in reading_views(state)]
    total = len(owners)
    rows = []
    for report in state['reports']:
        rid = report['id']
        kinds = Counter(c['kind'] for c in state.get('changes', []) if c['report'] == rid)
        covered = sum(rid in group for group in owners)
        exclusive = sum(group == {rid} for group in owners)
        rows.append({'report': rid, 'covered': covered, 'exclusive': exclusive,
                     'coverage_percent': round(100 * covered / total, 1) if total else 0,
                     'exclusive_percent': round(100 * exclusive / covered, 1) if covered else 0,
                     'decisions': dict(kinds)})
    return {'viewpoints': total, 'reports': rows}


def render_contribution(target, state):
    from .report_identity import label
    result = statistics(state)
    for report,row in zip(state['reports'],result['reports']):
        row['name']=report.get('name') or label(report.get('identity',{}))
        row['broker']=label(report.get('identity',{}))
    render_chart(target,result)
    lines=['# 信息贡献','','[[首页|返回知识库]]','',
           '观察每篇研报为共同观点提供了什么，以及哪些观点仍仅由它覆盖。','','![[信息贡献图.svg]]','','## 研报贡献','']
    for report,row in zip(state['reports'],result['reports']):
        lines += ['> [!abstract] '+row['name'],
                  '> [[研报/'+report['id']+'/首页|阅读观点]] · [[研报/'+report['id']+'/信息|研报信息]]',
                  '> ',
                  '> **覆盖 '+str(row['covered'])+' 个观点** · 全库占比 '+str(row['coverage_percent'])+'% · **当前独属 '+str(row['exclusive'])+' 个**',
                  '> ',
                  '> 加入时：'+' · '.join(name+' '+str(row['decisions'].get(key,0)) for key,name in [('new','新增'),('update','更新'),('conflict','冲突'),('support','补充'),('duplicate','重复')]),'']
    lines+=['## 统计口径','','覆盖可重叠，独属指当前仅由这一篇覆盖的知识库观点，会随追加研报而变化。加入时的分类按输入观点计次，多条输入可以合并为同一个观点，因此不等于当前覆盖数，也不代表事实质量评分。','']
    (target/'信息贡献.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    (target/'信息贡献.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    # Scoped callout styling, without changing user themes or enabling snippets.
    css = target/'.obsidian/snippets/research-increment.css'
    css.parent.mkdir(parents=True,exist_ok=True)
    css.write_text('.research-home mark, .research-home mark a, .research-home .cm-highlight, .markdown-preview-view:has(a.internal-link[data-href="研报索引"]) mark, .markdown-preview-view:has(a.internal-link[data-href="研报索引"]) mark a { background: transparent; color: #be2323; }\n.callout[data-callout="最新加入"] { --callout-color: 190, 35, 35; color: #be2323; }\n.callout[data-callout="最新加入"] a { color: #be2323; }\n',encoding='utf-8')
    config = target/'.obsidian/appearance.json'
    appearance = json.loads(config.read_text(encoding='utf-8')) if config.exists() else {}
    snippets = appearance.setdefault('enabledCssSnippets',[])
    if 'research-increment' not in snippets:snippets.append('research-increment')
    config.write_text(json.dumps(appearance,ensure_ascii=False,indent=2),encoding='utf-8')


def render_chart(target, result):
    """Self-contained Obsidian dashboard, with comparable scales and subset encoding."""
    from html import escape
    rows=result['reports'];total=result['viewpoints'];height=220+len(rows)*112
    svg=[f'<svg xmlns="http://www.w3.org/2000/svg" width="960" height="{height}" viewBox="0 0 960 {height}" role="img" aria-label="研报观点覆盖与独属贡献">',
         '<rect width="960" height="100%" rx="20" fill="#111c2b"/>',
         '<g font-family="Microsoft YaHei,Arial,sans-serif">',
         '<text x="36" y="42" fill="#94a7bd" font-size="13" letter-spacing="2">知识库 · 贡献总览</text>']
    unique=sum(r['exclusive'] for r in rows)
    for x,value,title in [(36,len(rows),'累计研报'),(340,total,'合并后的观点'),(644,unique,'当前独属观点')]:
        svg += [f'<text x="{x}" y="104" fill="#f4f7fb" font-size="42" font-weight="700">{value}</text>',
                f'<text x="{x}" y="134" fill="#94a7bd" font-size="14">{title}</text>']
    svg+=['<path d="M36 158 H924" stroke="#2a3a4e"/>',
          '<text x="36" y="187" fill="#b7c6d7" font-size="13">当前覆盖：青色为独属，蓝色为与其他研报共同覆盖</text>']
    for i,row in enumerate(rows):
        y=220+i*112;name=row.get('name','');short=name if len(name)<76 else name[:73]+'…'
        covered=780*row['covered']/max(total,1);exclusive=780*row['exclusive']/max(total,1)
        svg += [f'<text x="36" y="{y}" fill="#edf3fa" font-size="14"><title>{escape(name)}</title>{escape(short)}</text>',
                f'<rect x="36" y="{y+20}" width="780" height="14" rx="7" fill="#253449"/>',
                f'<rect x="36" y="{y+20}" width="{covered}" height="14" rx="7" fill="#648bc6"/>',
                f'<rect x="36" y="{y+20}" width="{exclusive}" height="14" rx="7" fill="#51ceba"/>',
                f'<text x="836" y="{y+33}" fill="#edf3fa" font-size="16">{row["coverage_percent"]}%</text>',
                f'<text x="36" y="{y+60}" fill="#94a7bd" font-size="12">覆盖 {row["covered"]} 个 · 独属 {row["exclusive"]} 个 · 共有 {row["covered"]-row["exclusive"]} 个</text>']
    svg+=['</g></svg>']
    (target/'信息贡献图.svg').write_text(''.join(svg),encoding='utf-8')
