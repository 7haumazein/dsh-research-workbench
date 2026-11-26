"""Evidence catalog and bound reading blocks shared by every plugin publication."""
import html
import re
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote
from .library_evidence import local_note

TOKEN=re.compile(r'\{\{([ETF]\d+)\}\}')
WIKI=re.compile(r'(!?)\[\[([^\]]+)\]\]')


class Rows(HTMLParser):
    def __init__(self):
        super().__init__();self.rows=[];self.row=None;self.cell=None
    def handle_starttag(self,tag,attrs):
        if tag=='tr':self.row=[]
        elif tag in ('td','th'):self.cell=[]
        elif tag=='br' and self.cell is not None:self.cell.append(' ')
    def handle_data(self,data):
        if self.cell is not None:self.cell.append(data)
    def handle_endtag(self,tag):
        if tag in ('td','th') and self.cell is not None:
            if self.row is not None:self.row.append(''.join(self.cell).strip())
            self.cell=None
        elif tag=='tr' and self.row is not None:
            self.rows.append(self.row);self.row=None


def table_rows(text):
    table=re.search(r'<table\b[^>]*>.*?</table>',text,re.S|re.I)
    if table:
        parser=Rows();parser.feed(table[0]);return parser.rows,table[0]
    rows=[]
    for line in text.splitlines():
        if line.strip().startswith('|'):
            cells=[x.strip() for x in re.split(r'(?<!\\)\|',line.strip().strip('|'))]
            if not all(re.fullmatch(r':?-+:?',x) for x in cells):rows.append(cells)
    return rows,''


def source_section(text):
    return text.split('### 数据来源',1)[1].split('\n## ',1)[0].strip() if '### 数据来源' in text else ''


def catalog(root,state):
    root=Path(root);items={};by_path={};counts={'E':0,'T':0,'F':0};views=[]
    from .reader_selection import archive_notes,read_note
    store=archive_notes(root,state)
    for view in state['views']:
        sources=[]
        for index,source in enumerate(view['sources']):
            ref=f"{view['id']}:{index}"
            block=source.get('block',source.get('statement',''))
            text=block+'\n'+source.get('charts','')
            # Offer the complete original chart/table inventory, including pages pruned
            # from a previous reading view. Relevance is selected by the host model.
            prefix=f"研报/{source['report']}/卡片/"
            for name in store['notes']:
                if name.startswith(prefix+'原表/') and name.endswith('.md'):
                    text+='\n[['+name[:-3]+']]'
                elif name.startswith(prefix+'原图/') and name.endswith('.md'):
                    description=state.get('figure_evidence',{}).get(name[:-3],{})
                    if description.get('kind') in ('chart','table','diagram'):text+='\n[['+name[:-3]+']]'
            for m in WIKI.finditer(text):
                dest,_,label=m[2].partition('|')
                kind='E' if '/数据/' in dest else 'T' if '/卡片/原表/' in dest else 'F' if '/卡片/原图/' in dest or m[1] else None
                if not kind:continue
                note=local_note(root,dest)
                body=read_note(root,dest,store)
                if note is None and body is None:continue
                if dest not in by_path:
                    counts[kind]+=1;key=kind+str(counts[kind]).zfill(4);by_path[dest]=key
                    body=body or ''
                    title=next((x.lstrip('# ') for x in body.splitlines() if x.startswith('# ')),label or Path(dest).stem)
                    item={'id':key,'kind':kind,'path':dest,'label':label or title,'title':title,'refs':[],
                          'report':source['report'],'broker':source.get('broker'),'date':source.get('date')}
                    if kind=='E':
                        item.update(context=next((x for x in body.splitlines() if x.startswith('对象：')),''),
                                    value=next((x.removeprefix('数值：').rstrip('。') for x in body.splitlines() if x.startswith('数值：')),label),
                                    source=source_section(body))
                        report=next(r for r in state['reports'] if r['id']==source['report'])
                        if Path(dest).stem in report.get('error_point_ids',[]) and '〔数值有误〕' not in item['label']:
                            item['label']+='〔数值有误〕'
                    elif kind=='T':
                        rows,raw=table_rows(body);item.update(rows=rows,raw_table=raw)
                        if rows and rows[0]:
                            from .report_render import table_heading
                            heading=table_heading(rows[0][0])
                            if heading and (not label or item['title'] in ('研报原表','原表')):
                                item.update(title=heading,label=heading)
                    else:
                        images=[im[2].split('|')[0] for im in WIKI.finditer(body) if im[1]]
                        item['images']=images if body else [dest]
                        item['visual_reading']=state.get('figure_evidence',{}).get(dest,{})
                    items[key]=item
                item=items[by_path[dest]]
                if ref not in item['refs']:item['refs'].append(ref)
            def replace(m):
                dest=m[2].split('|')[0]
                return '{{'+by_path[dest]+'}}' if dest in by_path else m[0]
            sources.append({**source,'ref':ref,'content':WIKI.sub(replace,block)})
        views.append({'id':view['id'],'title':view['title'],'related':view.get('related'),'sources':sources})
    return items,views


def prompt_items(items):
    result=[]
    for item in items.values():
        entry={k:v for k,v in item.items() if k!='raw_table'}
        if item['kind']=='T':entry['rows']=[{'index':i,'cells':row} for i,row in enumerate(item['rows'])]
        result.append(entry)
    return result


def bind(text,items):
    return TOKEN.sub(lambda m:'[['+items[m[1]]['path']+'|'+items[m[1]]['label']+']]',text)


def note_link(path,label):
    label=str(label).replace('|','&#124;').replace('[','&#91;').replace(']','&#93;').replace('\n',' ')
    return '['+label+']('+quote(path if path.endswith('.md') else path+'.md',safe='/')+')'


def used_data(group):
    return list(dict.fromkeys(key for key in TOKEN.findall(group['base']+' '+group['added']) if key.startswith('E')))


def render_support(root,group,items,sources):
    lines=[]
    for selected in group.get('evidence',[]):
        item=items[selected['id']]
        purpose=bind(selected['purpose'],items)
        lines.extend(['**'+note_link(item['path'],item['label'])+'**','',purpose,''])
        if item['kind']=='T':
            rows=item['rows'];header=rows[0]
            # A faithful row excerpt: original columns and values, every cell links back.
            lines.extend(['| '+' | '.join(str(c).replace('|','&#124;') for c in header)+' |',
                          '| '+' | '.join('---' for _ in header)+' |'])
            for i in selected['rows']:
                lines.append('| '+' | '.join(note_link(item['path'],cell) if cell else '' for cell in rows[i])+' |')
            lines.extend(['','<details><summary>展开完整原表</summary>',''])
            if item.get('raw_table'):lines.append(item['raw_table'])
            else:
                lines.extend(['| '+' | '.join(str(c).replace('|','&#124;') for c in row)+' |' for row in rows])
            lines.extend(['',note_link(item['path'],'原表与研报位置'),'','</details>',''])
        elif item['kind']=='F':
            for image in item.get('images',[]):
                if local_note(Path(root),image):lines.extend(['![[伴图]]'.replace('伴图',image),''])
    data=used_data(group)
    if data:
        lines.extend(['**本段数据与出处**','','| 指标与期间 | 本段引用 | 核对情况与依据 |','| --- | --- | --- |'])
        for key in data:
            item=items[key];section=item.get('source','')
            status=next((s.strip() for s in section.splitlines() if s.strip() and not s.startswith(('[','>','#'))),'当前来源为研报。')
            # Everything in the check column is clickable, including report-only states.
            period=re.search(r'期间：([^。]+)',item.get('context',''))
            context=item['title']+(' · '+period[1] if period else '')
            lines.append('| '+note_link(item['path'],context)+' | '+note_link(item['path'],item['label'])+' | '+note_link(item['path'],status)+' |')
        lines.append('')
        shown=set()
        for key in data:
            item=items[key];section=item.get('source','')
            quotes=[line for line in section.splitlines() if line.startswith('>')]
            urls=re.findall(r'\[([^\]]+)\]\((https?://[^)]+)\)',section)
            if not quotes or not urls:continue
            signature=(tuple(quotes),tuple(url for _,url in urls))
            if signature in shown:continue
            shown.add(signature)
            lines.extend(['<details><summary>'+html.escape(item['title']+'：查看已绑定来源摘录')+'</summary>','',
                          note_link(item['path'],item.get('context') or item['title']),'',
                          ' · '.join('['+label+']('+url+')' for label,url in urls),'',*quotes,'','</details>',''])
    originals=list(dict.fromkeys(m[0] for s in sources for m in re.finditer(r'\[\[[^\]]*/原文/[^\]]+\]\]',s.get('block',''))))
    if originals:lines.extend(['研报原文：'+' · '.join(originals),''])
    return lines
