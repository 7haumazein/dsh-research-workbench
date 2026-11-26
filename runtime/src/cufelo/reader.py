"""Qwen-authored reader explanations; deterministic one-step evidence pages."""
import html
import json
import re
from urllib.parse import quote,unquote

from .report_analysis import qwen_stage, validate_prose_numbers
from .storage import read_json, write_json, write_text


def clean_explanations(value,data,home=False):
    """Quarantine one faulty explanation without asking for the whole batch again."""
    if not isinstance(value,dict):raise ValueError('Expected explanation object')
    clean={'figures':[],'points':[]};records=[]
    for kind in clean:
        expected={r['id']:r for r in data[kind]};seen=set()
        rows=value.get(kind,[])
        if not isinstance(rows,list):rows=[]
        for row in rows:
            try:
                if not isinstance(row,dict) or row.get('id') not in expected or row['id'] in seen:raise ValueError('Invalid explanation ID')
                keys=('title','summary') if home else (('summary','explanation') if kind=='figures' else ('explanation',))
                for key in keys:
                    if not isinstance(row.get(key),str) or not row[key].strip():raise ValueError('Missing explanation text')
                    validate_prose_numbers(row[key],json.dumps(expected[row['id']],ensure_ascii=False))
                clean[kind].append(row);seen.add(row['id'])
            except (ValueError,KeyError,TypeError) as exc:records.append({'kind':kind,'id':row.get('id') if isinstance(row,dict) else None,'error':str(exc)})
        for missing in expected.keys()-seen:records.append({'kind':kind,'id':missing,'error':'Explanation unavailable; retain original evidence'})
    return clean,records


def explanation_point(point):
    # Reading meaning depends on the fact, not fresh timestamps from source checks.
    return {k:point.get(k) for k in ('id','subject','metric','period','unit','value','quote','content_type','value_quality','figure_id','source_anchors')}


def summarize_home(output,config):
    analysis=read_json(output/'20-extraction/report-analysis.json')
    claims=analysis['candidate']['claims']
    point_ids=analysis['fact_data_point_ids']
    figures=set();text_points={}
    for claim in claims:
        figures.update(claim.get('figure_ids',[]))
        ids=list(dict.fromkeys(claim.get('point_ids',[])+[point_ids[i] for i in claim.get('fact_indices',[])]))
        for pid in ids[:3]:
            point=read_json(output/f'20-extraction/data-points/{pid}.json')
            if point.get('figure_id'):figures.add(point['figure_id'])
            else:text_points[pid]=explanation_point(point)
    data={'figures':[],'points':list(text_points.values()),'report_claims':[{'title':c['title'],'statement':c['statement'],'point_ids':c['point_ids']} for c in claims]}
    for fid in sorted(figures):
        card=read_json(output/f'20-extraction/cards/{fid}.json')
        item={'id':fid,'title':card.get('interpreted_title',card['title'])}
        if card.get('latest_vision_run_id'):
            run=read_json(output/f"20-extraction/vision-runs/{fid}/{card['latest_vision_run_id']}.json")
            item['visual_interpretation']={k:run['candidate'][k] for k in ('axes','legends','analysis','limitations','data_points')}
        data['figures'].append(item)
    def validate(value):
        if not isinstance(value,dict) or set(value)!={'figures','points'}:raise ValueError('Expected figures and points')
        for kind,expected in (('figures',figures),('points',set(text_points))):
            rows=value[kind]
            if not isinstance(rows,list) or len({r['id'] for r in rows})!=len(rows) or not {r['id'] for r in rows}<=expected:raise ValueError('Invalid '+kind+' IDs')
            for row in rows:
                if not {'id','title','summary'}<=set(row):raise ValueError('Expected id title summary')
                for key,limit in (('title',40),('summary',110)):
                    if not isinstance(row[key],str) or not row[key].strip():raise ValueError('Expected explanation text')
                    source=next(r for r in data[kind] if r['id']==row['id'])
                    validate_prose_numbers(row[key],json.dumps(source,ensure_ascii=False))
    run=qwen_stage(output,'summarize-home',data,config,validate,'home-figure-summaries',normalizer=lambda value:clean_explanations(value,data,home=True))
    return run


def explain_evidence(output, config):
    issues=[]
    try:
        home=summarize_home(output,config)
        issues.extend(home.get('layout_binding_records',[]))
    except (RuntimeError,ValueError,KeyError,TypeError,FileNotFoundError) as exc:issues.append({'stage':'summarize-home','error':str(exc)})
    cards = [read_json(p) for p in sorted((output/'20-extraction/cards').glob('F*.json'))]
    points = [read_json(p) for p in sorted((output/'20-extraction/data-points').glob('D*.json'))]
    analysis_path=output/'20-extraction/report-analysis.json'
    referenced=set()
    if analysis_path.exists():
        analysis=read_json(analysis_path);fact_ids=analysis.get('fact_data_point_ids',[])
        for claim in analysis['candidate']['claims']:
            referenced.update(claim.get('point_ids',[]))
            referenced.update(fact_ids[i] for i in claim.get('fact_indices',[]))
    # Only explain facts used by the curated viewpoints; other evidence remains archived.
    points = [explanation_point(p) for p in points if p['record_status']=='active' and (p['id'] in referenced if analysis_path.exists() else not p.get('audit_fact'))]
    figures = []
    for card in cards:
        item = {k:card[k] for k in ('id','title','declared_source','source_anchors')}
        if card.get('latest_vision_run_id'):
            run=read_json(output/f"20-extraction/vision-runs/{card['id']}/{card['latest_vision_run_id']}.json")
            item['visual_interpretation']={k:run['candidate'][k] for k in ('title','axes','legends','analysis','limitations','data_points')}
        figures.append(item)
    explanations={'figures':{},'points':{},'model_run_ids':[], 'content_origin':'qwen_api'}
    saved=output/'20-extraction/reader-explanations.json'
    if saved.exists():explanations.update(read_json(saved))
    explanations['content_origin']='dsh_deepseek' if config.get('base_url')=='dsh://host' else 'qwen_api'
    # Every figure is explained once; point batches keep output comfortably bounded.
    batches=[points[i:i+10] for i in range(0,len(points),10)] or [[]]
    while len(batches)<len(figures):batches.append([])
    for i,batch in enumerate(batches):
        local_figures=figures[i:i+1]
        data={'figures':local_figures,'points':batch,'_progress':{'current':i+1,'total':len(batches)}}
        def validate(value):
            if not isinstance(value,dict) or set(value)!={'figures','points'}:raise ValueError('Expected figures and points')
            for kind,expected in (('figures',local_figures),('points',batch)):
                rows=value[kind]
                if not isinstance(rows,list) or len({r['id'] for r in rows})!=len(rows) or not {r['id'] for r in rows}<={r['id'] for r in expected}:raise ValueError('Invalid explanation IDs')
                for row in rows:
                    keys={'id','summary','explanation'} if kind=='figures' else {'id','explanation'}
                    if not keys<=set(row):raise ValueError('Invalid explanation fields')
                    for key in keys-{'id'}:
                        if not isinstance(row[key],str) or not row[key].strip():raise ValueError('Explanation must be text')
                        source=next(r for r in data[kind] if r['id']==row['id'])
                        validate_prose_numbers(row[key],json.dumps(source,ensure_ascii=False))
        try:run=qwen_stage(output,'explain-evidence',data,config,validate,f'reader-part-{i+1:03}',normalizer=lambda value:clean_explanations(value,data))
        except (RuntimeError,ValueError,KeyError,TypeError) as exc:
            issues.append({'stage':'explain-evidence','batch':i+1,'error':str(exc)});continue
        explanations['model_run_ids'].append(run['id'])
        issues.extend(run.get('layout_binding_records',[]))
        for kind in ('figures','points'):
            explanations[kind].update({r['id']:r for r in run['candidate'][kind]})
        explanations['issues']=issues
        write_json(output/'20-extraction/reader-explanations.json',explanations)
    explanations['issues']=issues
    write_json(output/'20-extraction/reader-explanations.json',explanations)
    return explanations


def reuse_saved_api(output, persist=True):
    """Explicit offline migration: reuse actual Qwen output; never invent fresh explanations."""
    result={'figures':{},'points':{},'model_run_ids':[], 'content_origin':'prior_qwen_api',
            'generation_notice':'本页复用此前已保存的千问 API 解读。今日新说明请求超时；专门针对各数据项的新解释尚未生成。'}
    analysis={}
    for path in sorted((output/'20-extraction/cards').glob('F*.json')):
        card=read_json(path)
        if not card.get('latest_vision_run_id'):continue
        run=read_json(output/f"20-extraction/vision-runs/{card['id']}/{card['latest_vision_run_id']}.json")
        claim=run['candidate']['analysis']['claim']
        explanation=claim+'\n\n'+run['candidate']['analysis']['reasoning']
        result['figures'][card['id']]={'id':card['id'],'summary':claim,'explanation':explanation}
        result['model_run_ids'].append(run['id']);analysis[card['id']]=explanation
    for path in (output/'20-extraction/data-points').glob('D*.json'):
        point=read_json(path)
        if point['record_status']!='active':continue
        explanation=analysis.get(point.get('figure_id'))
        if explanation:explanation='所属图片的整体解读：\n\n'+explanation
        else:explanation='本项原文：\n\n'+point.get('quote','原文摘录未提供')
        result['points'][point['id']]={'id':point['id'],'explanation':explanation}
    if persist:write_json(output/'20-extraction/reader-explanations.json',result)
    return result


def reader_pages(output,vault):
    from .source_links import SourceLinks
    source_links=SourceLinks(output)
    path=output/'20-extraction/reader-explanations.json'
    from .export import wiki
    result=reuse_saved_api(output,persist=False)
    if path.exists():
        saved=read_json(path)
        for kind in ('figures','points'):result[kind].update(saved.get(kind,{}))
    cards={p.stem:read_json(p) for p in (output/'20-extraction/cards').glob('*.json')}
    figures={k:v for k,v in cards.items() if k.startswith('F')}
    for fid,f in figures.items():
        result['figures'].setdefault(fid,{'id':fid,'summary':'原研报图片。','explanation':'图片内容见原图。'})
    points=[read_json(p) for p in (output/'20-extraction/data-points').glob('D*.json')]
    analysis_path=output/'20-extraction/report-analysis.json'
    claims=read_json(analysis_path)['candidate']['claims'] if analysis_path.exists() else []
    point_map={p['id']:p for p in points}
    unbound_path=output/'20-extraction/unbound-numbers.json'
    unbound_lookup={(r['claim_id'],r['literal']):r['page'] for r in read_json(unbound_path)} if unbound_path.exists() else {}
    blocks_path=output/'10-normalized/block-index.json'
    blocks={b['id']:b['text'] for b in read_json(blocks_path)} if blocks_path.exists() else {}
    def explanation_text(value):
        # Runtime/model details stay in JSON receipts, never in reading prose.
        value=re.sub(r'^所属图片的千问解读（复用）：','所属图片的整体解读：',value)
        return re.sub(r'[^。！？\n]*(?:千问|Qwen|API|网关|人工复核|待复核|人工审核)[^。！？\n]*[。！？]?', '',value,flags=re.I).strip()
    def table_view(table):
        raw=table.get('raw_table','')
        if re.search(r'<table\b',raw,re.I):return raw
        return '<table>'+''.join('<tr>'+''.join('<td>'+html.escape(str(cell))+'</td>' for cell in row)+'</tr>' for row in table.get('rows',[]))+'</table>'
    def evidence(dp):
        if dp.get('figure_id') in figures:
            return '## 原文证据 · 图片\n\n'+image(dp['figure_id'])+('图中对应记录：'+dp['quote']+'\n\n' if dp.get('quote') else '')
        from .report_render import matching_table_ids
        tables=[cards[t] for t in matching_table_ids(dp,cards) if t in cards]
        body='## 原文证据 · '+('表格' if tables else '正文段落')+'\n\n'
        if tables:
            body+='\n\n'.join(table_view(t) for t in tables)+'\n\n'
            if dp.get('cell') is not None:body+='对应原表第'+str(dp['cell'][0]+1)+'行、第'+str(dp['cell'][1]+1)+'列。\n\n'
        else:
            for anchor in dp.get('source_anchors',[]):
                raw=blocks.get(anchor,'')
                raw=re.sub(r'(?m)^\^src-[\w-]+\s*$','',raw).strip()
                if raw:body+='原文段落：\n\n'+raw+'\n\n'
        if dp.get('quote'):body+='本项引用的原句：\n\n> '+dp['quote'].replace('\n','\n> ')+'\n\n'
        return body
    def image(fid):
        f=figures[fid]
        return '!'+wiki('附件/原图/'+fid+'.'+f['image_path'].rsplit('.',1)[1])+'\n\n'
    def originals(anchors):
        return source_links.links(anchors)
    def source(dp):
        from .source_check import source_markdown
        return '# 数据来源：'+dp['metric']+'\n\n'+source_markdown(output,dp)+originals(dp['source_anchors'])+'\n'
    for dp in points:
        item=result['points'].get(dp['id'],{'explanation':''})
        dest=vault/('数据/'+dp['id']+'.md')
        from .claim_evidence import number_label
        from .data_page import data_header
        body=data_header(dp.get('subject'),dp['metric'],dp.get('period'),number_label(dp))
        from .source_check import source_markdown
        body+=source_markdown(output,dp)
        body+=evidence(dp)
        explanation=explanation_text(item['explanation'])
        if explanation:body+='## 核心解释\n\n'+explanation+'\n\n'
        from .claim_evidence import linked_prose
        related=[(i,c) for i,c in enumerate(claims) if dp['id'] in c.get('point_ids',[])]
        if related:
            body+='## 在核心观点中的作用\n\n'
            for i,c in related:
                cid=f'C{i+1:03}'
                body+=wiki('结论/'+cid,c['title'])+'\n\n'+linked_prose(c['reasoning'],point_map,lambda literal:unbound_lookup.get((cid,literal),'结论/'+cid))+'\n\n'
        from .claim_evidence import calculation_markdown, calculation_error_reason, calculation_basis_reason
        if not (calculation_error_reason(output,dp) or calculation_basis_reason(output,dp)):body+=calculation_markdown(output,dp['id'])
        body+=originals(dp['source_anchors'])+'\n\n'
        write_text(dest,body)
        write_text(vault/('来源/'+dp['id']+'.md'),source(dp))
    for fid,f in figures.items():
        item=result['figures'].get(fid)
        if item is None:continue
        dest=vault/('卡片/原图/'+fid+'.md')
        technical=dest.read_text(encoding='utf-8')
        related=[d for d in points if d.get('figure_id')==fid and d['record_status']=='active']
        source_body='当前来源为研报。研报声明来源：'+f['declared_source']+'。原始来源核验情况按数据项记录。\n\n'
        if not related:source_body+='尚未提取可追溯的数据项。'
        full_links='\n'.join('- '+wiki('数据/'+d['id'],d['metric']+' · '+d.get('period','期间待确认')) for d in related)
        write_text(vault/('来源/'+fid+'.md'),'# 图片数据来源\n\n当前来源为研报。研报声明来源：'+f['declared_source']+'。\n\n'+full_links+'\n\n'+originals(f['source_anchors']))
        body='# '+f.get('interpreted_title',f['title'])+'\n\n'+image(fid)+'## 核心解释\n\n'+explanation_text(item['explanation'])+'\n\n'
        body+='## 来源与原文\n\n'+source_body+'\n\n'+wiki('来源/'+fid,'数据来源与核验进度')+' · '+originals(f['source_anchors'])+'\n\n'
        from .source_check import source_markdown
        for d in related:
            if d.get('source_check'):
                body+='#### '+d['metric']+' · '+d.get('period','')+'\n\n'+source_markdown(output,d)
        write_text(dest,body)
    from .report_identity import identity,label
    origin='研报出处：'+label(identity(output))
    for folder in ('数据','卡片'):
        for note in (vault/folder).rglob('*.md'):
            text=note.read_text(encoding='utf-8')
            if '研报出处：' not in text:
                heading,_,body=text.partition('\n')
                write_text(note,heading+'\n\n'+origin+'\n'+body)
    home=vault/'首页.md'
    if not analysis_path.exists():
        body=home.read_text(encoding='utf-8')+'\n## 原图与简短说明\n\n'
        for fid,item in result['figures'].items():
            body+='- '+wiki('卡片/原图/'+fid,figures[fid].get('interpreted_title',figures[fid]['title']))+'：'+explanation_text(item['summary'])+'\n'
        write_text(home,body)
    write_json(vault/'_meta/reader-explanations.json',read_json(path) if path.exists() else result)


def browser_pages(vault, notes=None):
    """Small offline Markdown view with real HTML targets, images and block anchors."""
    def inline(value):
        tokens=[]
        def token(s):
            tokens.append(s);return '\x00'+str(len(tokens)-1)+'\x00'
        value=re.sub(r'==(.+?)==',lambda m:token('<mark class="research-added" style="background:transparent;color:#be2323">'+inline(m[1])+'</mark>'),value)
        value=re.sub(r'<span class="research-added" style="color:#be2323">(.*?)</span>',lambda m:token('<span class="research-added" style="color:#be2323">'+inline(html.unescape(m[1]))+'</span>'),value)
        def wikilink(m):
            target,_,label=m.group(2).partition('|')
            filename,_,anchor=target.partition('#')
            if filename.endswith('.md'):filename=filename[:-3]
            href=quote(filename+('.html' if not (vault/filename).is_file() else ''),safe='/')
            if anchor:href+='#'+quote(anchor.lstrip('^'),safe='-')
            if m.group(1):return token('<img loading="lazy" src="/'+quote(filename,safe='/')+'" alt="原研报图片">')
            style=' style="color:#b42318;font-weight:700"' if '〔数值有误〕' in label else ''
            return token('<a href="'+href+'"'+style+'>'+html.escape(label or filename)+'</a>')
        value=re.sub(r'(!?)\[\[([^\]]+)\]\]',wikilink,value)
        def local_note(m):
            destination=m[2]
            filename,_,anchor=destination.partition('#')
            href=quote(unquote(filename[:-3])+'.html',safe='/')
            if anchor:href+='#'+quote(anchor,safe='-')
            return token('<a href="'+href+'">'+html.escape(m[1])+'</a>')
        value=re.sub(r'\[([^\]]+)\]\(([^\s():]+\.md(?:#[^\s)]*)?)\)',local_note,value)
        value=re.sub(r'\[([^\]]+)\]\((https?://[^\s)]+)\)',lambda m:token('<a href="'+html.escape(m[2],quote=True)+'" rel="noreferrer">'+html.escape(m[1])+'</a>'),value)
        value=html.escape(value)
        value=re.sub(r'\*\*([^*\n]+)\*\*',r'<strong>\1</strong>',value)
        value=re.sub(r'\x00(\d+)\x00',lambda m:tokens[int(m[1])],value)
        return value
    from html.parser import HTMLParser
    class TableHTML(HTMLParser):
        allowed={'table','tr','td','th','thead','tbody','tfoot','br','strong','em','sup','sub'}
        def __init__(self):super().__init__();self.output=[]
        def handle_starttag(self,tag,attrs):
            if tag in self.allowed:self.output.append('<'+tag+'>')
        def handle_endtag(self,tag):
            if tag in self.allowed:self.output.append('</'+tag+'>')
        def handle_data(self,data):self.output.append(html.escape(data))
    for path in (vault.rglob('*.md') if notes is None else notes):
        # All links are relative to the vault root, regardless of page depth.
        depth=len(path.relative_to(vault).parts)-1
        base='../'*depth or './'
        body=[];code=False;markdown_table=False;new_content=False
        markdown=re.sub(r'\A---\r?\n.*?\r?\n---\r?\n','',path.read_text(encoding='utf-8'),count=1,flags=re.S)
        for line in markdown.splitlines():
            if not code and line.startswith('> [!最新加入]'):
                if new_content:body.append('</div>')
                body.append('<div class="latest-contribution" style="color:#be2323;border-left:3px solid #be2323;padding:8px 18px"><strong>本次新增内容</strong>')
                new_content=True
                continue
            if new_content and not line.startswith('>'):
                body.append('</div>');new_content=False
            if not code and line.startswith('|') and line.rstrip().endswith('|'):
                cells=re.split(r'(?<!\\)\|',line.strip()[1:-1])
                if all(re.fullmatch(r'\s*:?-+:?\s*',cell) for cell in cells):continue
                tag='td' if markdown_table else 'th'
                if not markdown_table:body.append('<table>');markdown_table=True
                body.append('<tr>'+''.join('<'+tag+'>'+inline(cell.strip().replace('\\|','|'))+'</'+tag+'>' for cell in cells)+'</tr>')
                continue
            if markdown_table:body.append('</table>');markdown_table=False
            if line.startswith('```'):
                body.append('</code></pre>' if code else '<pre><code>');code=not code;continue
            if code:body.append(html.escape(line)+'\n');continue
            if line in ('</details>',) or re.fullmatch(r'<details><summary>[^<>]+</summary>',line):body.append(line);continue
            # Convert literal block IDs in original report into browser anchors.
            line=re.sub(r'(?<!#)\^([\w-]+)',lambda m:'\x01'+m[1]+'\x02',line)
            anchors=re.findall(r'\x01([^\x02]+)\x02',line)
            line=re.sub(r'\x01[^\x02]+\x02','',line)
            body.extend('<span id="'+html.escape(a,quote=True)+'"></span>' for a in anchors)
            if re.search(r'</?(?:table|tr|td|th|thead|tbody|tfoot)\b',line,re.I):
                table=TableHTML();table.feed(line);body.append(''.join(table.output));continue
            heading=re.match(r'^(#{1,6}) (.*)',line)
            if heading:body.append(f'<h{len(heading[1])}>'+inline(heading[2])+f'</h{len(heading[1])}>')
            elif line.startswith('> '):body.append('<blockquote>'+inline(line[2:])+'</blockquote>')
            elif line.strip():body.append('<p>'+inline(line)+'</p>')
        if markdown_table:body.append('</table>')
        if new_content:body.append('</div>')
        page='<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><base href="'+base+'"><meta name="viewport" content="width=device-width"><title>'+html.escape(path.stem)+'</title><style>body{max-width:960px;margin:32px auto;padding:0 24px;font:17px/1.8 system-ui;color:#25343d}table{border-collapse:collapse;width:100%;margin:20px 0}th,td{padding:10px 14px;border-bottom:1px solid #dde8eb;text-align:left}th{background:#f4f6f7;white-space:nowrap}img{display:block;max-width:100%;height:auto;margin:20px 0}a{color:#7352bd;text-decoration:underline;text-underline-offset:3px}a:hover{color:#56329b}.latest-contribution a,.research-added a{color:inherit}pre{overflow:auto;font-size:12px;background:#f4f6f7;padding:14px}details{margin:24px 0;color:#52636b}h2{margin-top:42px;font-size:28px;line-height:1.45;border-bottom:2px solid #dde8eb;padding-bottom:10px}</style></head><body><a href="首页.html">返回研报首页</a>'+''.join(body)+'</body></html>'
        # Images must resolve against the vault base on both file:// and localhost.
        page=page.replace('src="/','src="')
        write_text(path.with_suffix('.html'),page)
    if (vault/'首页.html').exists():write_text(vault/'精要.html',(vault/'首页.html').read_text(encoding='utf-8'))
    manifest_path=vault.parent/'00-source/import-manifest.json'
    if manifest_path.exists() and (vault/'首页.html').exists():
        manifest=read_json(manifest_path)
        write_text(vault/(manifest['report_id']+'_研报精要.html'),(vault/'首页.html').read_text(encoding='utf-8'))
