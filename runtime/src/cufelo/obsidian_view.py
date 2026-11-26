"""A small, readable Obsidian graph backed by existing report evidence."""
import re
import shutil
from urllib.parse import unquote

from .storage import read_json, write_json, write_text


def repair_local_links(output, vault):
    """Copy real upstream images and remove unresolved note targets, not their text."""
    source=(output/'00-source').resolve()
    files={p.relative_to(vault).as_posix():p for p in vault.rglob('*') if p.is_file()}
    names={}
    for rel,p in files.items():
        names.setdefault(p.stem,[]).append(rel)
    originals={}
    for path in (output/'20-extraction/cards').glob('F*.json'):
        card=read_json(path)
        rel='附件/原图/'+card['id']+'.'+card['image_path'].rsplit('.',1)[-1]
        if rel in files:originals[(source/card['image_path']).resolve()]=rel
    missing={};copied=set()
    for page in list(vault.rglob('*.md')):
        text=page.read_text(encoding='utf-8')
        def image(m):
            raw=unquote(m[2].strip().strip('<>'))
            if raw.startswith(('https://','http://','data:')):return m[0]
            name=raw.split('#',1)[0]
            target=(source/name).resolve()
            if target in originals:return '![['+originals[target]+']]'
            if target.is_relative_to(source) and target.is_file():
                rel='附件/原文/'+target.relative_to(source).as_posix()
                dest=vault/rel;dest.parent.mkdir(parents=True,exist_ok=True)
                if rel not in copied:shutil.copy2(target,dest);copied.add(rel)
                files[rel]=dest
                return '![['+rel+']]'
            candidates=[name]
            local=(page.parent/name).resolve()
            if local.is_relative_to(vault.resolve()):candidates.append(local.relative_to(vault.resolve()).as_posix())
            for candidate in candidates:
                if candidate in files:return '![['+candidate+']]'
            missing.setdefault(page.relative_to(vault).as_posix(),[]).append(raw)
            return m[1] or '原图未提供'
        text=re.sub(r'!\[([^\]]*)\]\(([^)]+)\)',image,text)
        def wiki(m):
            target,sep,label=m[2].partition('|')
            filename,hashmark,anchor=target.partition('#')
            if not filename:return m[0]
            key=unquote(filename)
            if re.fullmatch(r'来源/D\d+',key) and key.replace('来源/','数据/',1)+'.md' in files:
                key=key.replace('来源/','数据/',1)
            upstream=(source/key).resolve()
            if m[1] and upstream in originals:
                return '![['+originals[upstream]+']]'
            if m[1] and upstream.is_relative_to(source) and upstream.is_file():
                rel='附件/原文/'+upstream.relative_to(source).as_posix()
                dest=vault/rel;dest.parent.mkdir(parents=True,exist_ok=True)
                if rel not in copied:shutil.copy2(upstream,dest);copied.add(rel)
                files[rel]=dest;key=rel
            candidates=[key,key+'.md']
            local=(page.parent/key).resolve()
            if local.is_relative_to(vault.resolve()):
                rel=local.relative_to(vault.resolve()).as_posix();candidates.extend([rel,rel+'.md'])
            resolved=next((c for c in candidates if c in files),None)
            if not resolved and len(names.get(key,[]))==1:resolved=names[key][0]
            if resolved:
                resolved=resolved[:-3] if resolved.endswith('.md') else resolved
                return m[1]+'[['+resolved+('#'+anchor if hashmark else '')+('|'+label if sep else '')+']]'
            missing.setdefault(page.relative_to(vault).as_posix(),[]).append(target)
            return label or filename
        text=re.sub(r'(!?)\[\[([^\]]+)\]\]',wiki,text)
        if text!=page.read_text(encoding='utf-8'):write_text(page,text)
    return {'missing_targets':missing,'copied_images':sorted(copied)}


def build_graph(output, vault):
    """Graph notes reuse saved model text; no fresh analysis or model requests."""
    from .export import wiki
    from .claim_evidence import number_label
    from .data_page import data_header
    from .source_check import source_markdown
    manifest=read_json(output/'00-source/import-manifest.json')
    analysis=output/'20-extraction/report-analysis.json'
    claims=read_json(analysis)['candidate']['claims'] if analysis.exists() else []
    points={p.stem:read_json(p) for p in (output/'20-extraction/data-points').glob('D*.json')}
    cards={p.stem:read_json(p) for p in (output/'20-extraction/cards').glob('*.json')}
    previous=vault/'_meta/obsidian-view.json'
    old=read_json(previous).get('managed_notes',[]) if previous.exists() else []
    managed=[]
    def name(kind,identifier,title):
        title=re.sub(r'[<>:"/\\|?*\r\n]',' ',title).strip().rstrip('.')
        return '关系图谱/'+kind+' · '+identifier+' · '+title
    def save(path,body):
        write_text(vault/(path+'.md'),body);managed.append(path+'.md')
    hub='关系图谱/研报总览'
    knowledge_hub='关系图谱/知识库'
    audit_hub='关系图谱/数据核查'
    claim_paths={i:name('观点',f'{i+1:02}',c['title']) for i,c in enumerate(claims)}
    selected=set();figures=set();by_claim={}
    for i,c in enumerate(claims):
        page=vault/f'结论/C{i+1:03}.md'
        body=page.read_text(encoding='utf-8') if page.exists() else c['statement']+'\n\n'+c['reasoning']
        ids=set(c.get('point_ids',[]))|set(re.findall(r'\[\[数据/(D\d+)',body))
        by_claim[i]=ids;selected.update(ids);figures.update(c.get('figure_ids',[]))
    errors=output/'20-extraction/reader-errors.json'
    if errors.exists():
        for row in read_json(errors)['errors']:selected.update(row['point_ids'][:1])
    for pid in selected:
        if pid in points and points[pid].get('figure_id'):figures.add(points[pid]['figure_id'])
    from .selected_data import select_points
    selected &= set(select_points(output)['selected'])
    data_paths={pid:name('数据',pid,p['metric']+' · '+p.get('period','')) for pid,p in points.items() if pid in selected}
    figure_paths={fid:name('图表',fid,cards[fid].get('interpreted_title',cards[fid]['title'])) for fid in figures if fid in cards}
    home='# '+manifest['report_id']+'\n\n'+wiki('首页','阅读研报精要')+'\n\n## 核心观点\n\n'
    home+='\n'.join('- '+wiki(path,claims[i]['title']) for i,path in claim_paths.items())
    if not claims:home+='本报告尚无已生成的观点，'+wiki('原文/研报原文','查看已有原文')+'。\n'
    for i,path in claim_paths.items():
        src=vault/f'结论/C{i+1:03}.md'
        body=src.read_text(encoding='utf-8') if src.exists() else '# '+claims[i]['title']+'\n\n'+claims[i]['statement']
        body+='\n## 关键证据\n\n'
        body+='\n'.join('- '+wiki(data_paths[pid],points[pid]['metric']+' · '+number_label(points[pid])) for pid in sorted(by_claim[i]) if pid in data_paths)
        body+='\n'+ '\n'.join('- '+wiki(figure_paths[fid],cards[fid].get('interpreted_title',cards[fid]['title'])) for fid in claims[i].get('figure_ids',[]) if fid in figure_paths)
        body+='\n\n'+wiki(knowledge_hub,'返回知识库')+'\n';save(path,body)
    for pid,path in data_paths.items():
        p=points[pid]
        body=data_header(p['subject'],p['metric'],p.get('period'),number_label(p))+source_markdown(output,p)
        if p.get('quote'):body+='## 研报原文\n\n> '+p['quote'].replace('\n','\n> ')+'\n\n'
        body+=wiki('数据/'+pid,'查看完整原文与数据详情')+'\n\n'
        body+='\n'.join(wiki(claim_paths[i],claims[i]['title']) for i,ids in by_claim.items() if pid in ids)
        if p.get('figure_id') in figure_paths:body+='\n\n'+wiki(figure_paths[p['figure_id']],'对应原图')
        save(path,body)
    for fid,path in figure_paths.items():
        src=vault/f'卡片/原图/{fid}.md'
        body=src.read_text(encoding='utf-8') if src.exists() else '# '+cards[fid]['title']+'\n\n'+wiki('原文/研报原文','查看原文')
        body+='\n\n'+' · '.join(wiki(data_paths[pid],points[pid]['metric']) for pid in data_paths if points[pid].get('figure_id')==fid)
        save(path,body)
    if selected and not claim_paths:home+='\n## 关键数据\n\n'+'\n'.join('- '+wiki(path,points[pid]['metric']) for pid,path in data_paths.items())
    elif errors.exists():
        erroneous={pid for row in read_json(errors)['errors'] for pid in row['point_ids'][:1]}
        extra=erroneous-set().union(*by_claim.values()) if by_claim else erroneous
        if extra:home+='\n## 错误核对\n\n'+'\n'.join('- '+wiki(data_paths[pid],points[pid]['metric']) for pid in sorted(extra) if pid in data_paths)
    save(knowledge_hub,home)
    audit_body='# 数据核查\n\n保留研报原值，查看差异、计算与原始披露依据。\n\n'
    audit_paths=[]
    for row in read_json(errors)['errors'] if errors.exists() else []:
        pid=row['point_ids'][0]
        if pid not in points or pid not in selected:continue
        p=points[pid];path=name('核查',pid,p['metric']+' · '+p.get('period',''))
        corrected=row.get('computed_value')
        if corrected is None:corrected=(row.get('calculation') or {}).get('converted_value')
        if corrected is not None:
            from decimal import Decimal, ROUND_HALF_UP
            corrected=format(Decimal(str(corrected)).quantize(Decimal('.01'),rounding=ROUND_HALF_UP),'f').rstrip('0').rstrip('.')+' '+p['unit']
        else:corrected='查看原始披露'
        body='# '+p['metric']+'\n\n**研报原值：'+number_label(p)+' → 核查结果：'+corrected+'**\n\n'+source_markdown(output,p)
        if p.get('quote'):body+='## 研报原文\n\n> '+p['quote'].replace('\n','\n> ')+'\n\n'
        body+='\n'+wiki('数据/'+pid,'完整数据与原文')+' · '+wiki(audit_hub,'全部核查结果')+'\n'
        save(path,body);audit_paths.append(path)
        audit_body+='- '+wiki(path,p['metric']+' · '+number_label(p))+'\n'
    if not audit_paths:audit_body+='暂未发现数值错误。\n'
    audit_body+='\n'+wiki('来源/核查范围','查看已核查的数据与来源')+'\n'
    save(audit_hub,audit_body)
    save(hub,'# '+manifest['report_id']+'\n\n## 数据核查\n\n'+wiki(audit_hub,'原值、差异与依据')+'\n\n## 知识库\n\n'+wiki(knowledge_hub,'观点、数据、图表与原文')+'\n')
    homepage=vault/'首页.md'
    if homepage.exists():
        text=homepage.read_text(encoding='utf-8')
        text=re.sub(r'(?m)^\s*\[\[(?:关系图谱/研报总览|研报核查与知识库\.canvas)(?:\|[^\]]*)?\]\]\s*$', '',text)
        write_text(homepage,text)
    root=vault.resolve()
    for rel in set(old)-set(managed):
        p=(vault/rel).resolve()
        if p.is_relative_to(root/'关系图谱') and p.is_file():p.unlink()
    graph=vault/'.obsidian/graph.json'
    settings=read_json(graph) if graph.exists() else {}
    settings.update(search='path:"关系图谱"',hideUnresolved=True,showAttachments=False,showTags=False,showOrphans=False,
                    colorGroups=[{'query':'path:"关系图谱/核查" OR path:"关系图谱/数据核查"','color':{'a':1,'rgb':12343407}},
                                 {'query':'path:"关系图谱/观点" OR path:"关系图谱/知识库"','color':{'a':1,'rgb':3779032}},
                                 {'query':'path:"关系图谱/数据"','color':{'a':1,'rgb':14782608}},
                                 {'query':'path:"关系图谱/图表"','color':{'a':1,'rgb':4697150}}])
    write_json(graph,settings)
    link_report=repair_local_links(output,vault)
    record={'managed_notes':managed,'node_count':len(managed),'links':link_report}
    write_json(previous,record)
    return record


def build_canvas(vault,audit_hub,knowledge_hub,audit_paths,claim_paths,figure_paths,cards):
    """Native Obsidian Canvas: fixed left/right arrangement with real note embeds."""
    nodes=[{'id':'audit-group','type':'group','x':0,'y':140,'width':850,'height':1090,'label':'纠错功能 · 数据核查','color':'1'},
           {'id':'knowledge-group','type':'group','x':920,'y':140,'width':850,'height':1090,'label':'知识库功能 · 观点与证据','color':'4'},
           {'id':'title','type':'text','x':0,'y':-40,'width':1770,'height':130,
            'text':'# 研报核查与知识库\n\n左边查清数字与依据，右边连接观点、数据和原文。'}]
    edges=[]
    def note(identifier,path,x,y,w,h,color):
        nodes.append({'id':identifier,'type':'file','file':path+'.md','x':x,'y':y,'width':w,'height':h,'color':color})
    def edge(identifier,a,b,color,label,side='bottom',to='top'):
        edges.append({'id':identifier,'fromNode':a,'fromSide':side,'toNode':b,'toSide':to,'toEnd':'arrow','color':color,'label':label})
    note('audit-root',audit_hub,30,200,790,180,'1')
    note('knowledge-root',knowledge_hub,950,200,790,180,'4')
    edge('shared-evidence','audit-root','knowledge-root','5','核实与理解，相互连接','right','left')
    for i,path in enumerate(audit_paths[:3]):
        nid='audit-'+str(i);note(nid,path,30,450+i*250,790,200,'1')
        edge('audit-edge-'+str(i),'audit-root',nid,'1','核查依据')
    if not audit_paths:
        nodes.append({'id':'audit-empty','type':'text','x':30,'y':450,'width':790,'height':200,'color':'4','text':'## 暂未发现数值错误\n\n点击上方数据核查，查看已取得的来源与核查范围。'})
    for i,path in list(claim_paths.items())[:2]:
        x=950+(i%2)*410;y=450+(i//2)*410
        note('claim-'+str(i),path,x,y,380,330,'4')
        edge('claim-edge-'+str(i),'knowledge-root','claim-'+str(i),'4','核心观点')
    if claim_paths:
        first_path=vault/(next(iter(claim_paths.values()))+'.md')
        related=re.findall(r'\[\[数据/(D\d+)',first_path.read_text(encoding='utf-8'))
        if related and (vault/f'数据/{related[0]}.md').is_file():
            note('key-data','数据/'+related[0],950,860,380,330,'5')
            edge('data-edge','claim-0','key-data','5','支撑数据')
    if figure_paths:
        fid=next(iter(sorted(figure_paths)));card=cards[fid]
        image='附件/原图/'+fid+'.'+card['image_path'].rsplit('.',1)[-1]
        if (vault/image).is_file():
            nodes.append({'id':'source-image','type':'file','file':image,'x':1360,'y':860,'width':380,'height':330,'color':'5'})
            edge('image-edge','knowledge-root','source-image','5','原始图表')
    else:
        note('original-text','原文/研报原文',1360,860,380,330,'5')
        edge('original-edge','knowledge-root','original-text','5','研报原文')
    write_json(vault/'研报核查与知识库.canvas',{'nodes':nodes,'edges':edges})
