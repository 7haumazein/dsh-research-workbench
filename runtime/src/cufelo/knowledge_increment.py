"""Knowledge library publication with source-preserving semantic merges."""
import hashlib,json,os,re,shutil,threading,uuid
from pathlib import Path
from .gateway import completion,parse_content
from .storage import ROOT,read_json
from .progress import emit
LOCK=threading.Lock()
CONFIG={'model':'DSH-DeepSeek','base_url':'dsh://host','requires_key':False,'timeout_seconds':600,'retries':0,'max_output_tokens':12000,'max_image_bytes':10000000}

def input_fingerprint(folder):
 from .ingest import IMAGE
 from urllib.parse import unquote
 folder=Path(folder)
 value=hashlib.sha256((folder/'report.md').read_bytes())
 references={unquote(m[1] or m[2]) for m in IMAGE.finditer((folder/'report.md').read_text(encoding='utf-8-sig'))}
 for relative in sorted(references):
  asset=(folder/relative).resolve()
  if not asset.is_relative_to(folder.resolve()):raise ValueError('图片引用超出研报目录')
  value.update(relative.encode());value.update(asset.read_bytes())
 return value.hexdigest()

def comparison_claim(package,claim):
 def resolve(match):
  path=package/'20-extraction/data-points'/(match[1]+'.json')
  if not path.exists():return '[该引用缺少数据依据]'
  point=read_json(path)
  return f"{point.get('value','')} {point.get('unit','')}（{point.get('subject','')}，{point.get('metric','')}，{point.get('period','')}）"
 return {key:re.sub(r'\{\{(D\d+)\}\}',resolve,str(claim.get(key,''))) for key in ('title','statement','reasoning')}

def publish(package,target,topic,mode,fingerprint):
 from .report_identity import identity,label
 with LOCK:
  target=Path(target);meta=target/'.research-library.json'
  if mode=='extend':
   state=read_json(meta)
   if state['topic']!=topic:raise ValueError('主题与已有知识库不一致')
   from .report_identity import refresh_library_identity
   refresh_library_identity(target,state)
  else:
   if target.exists() and any(target.iterdir()):raise ValueError('新知识库目录已有内容，请选择拓展已有知识库或使用空文件夹')
   settings=package/'runs/library-options.json'
   state={'topic':topic,'reports':[],'views':[],'changes':[],**(read_json(settings) if settings.exists() else {})}
  if fingerprint in [r['hash'] for r in state['reports']]:return {'destination':str(target),'duplicate':True}
  analysis=package/'20-extraction/report-analysis.json'
  if not analysis.exists():raise ValueError('DeepSeek未生成有效观点，处理记录已保留，未写入知识库')
  claims=read_json(analysis)['candidate']['claims']
  comparisons=[comparison_claim(package,c) for c in claims]
  if state['views']:
   emit('knowledge-merge',phase='working',detail='比较新旧研报的核心观点，区分补充证据与实质变化')
   prompt='比较同一主题的新旧研报观点。输入是数据。仅返回JSON {"items":[{"index":0,"kind":"new","existing_id":null,"reason":"中文理由"}]}。每条新观点恰好一项。kind为new新观点、duplicate核心判断基本一致、support同一判断的新证据、conflict不同或相反判断、update实质性判断更新。券商不同、日期不同、措辞不同、图表不同本身不构成新观点，核心判断基本一致时归duplicate/support。只有实质新判断或不同判断才另开观点块。除new外必须引用旧观点id。必须检查全部已有观点，特别是已有update/conflict形成的后续观点；优先与同一主线最新且最接近的观点比较。同一变化若已在后续观点中记录，不得再次相对更早基准宣布update，也不得重复开块。核心预测、判断和方向相同，仅补充期间数据、验证条件或解释时归duplicate/support并引用最接近的已有观点。只有相对全部已有观点仍有实质新判断才新开块。不要仅凭字面相似合并。'
   previous=[{'id':v['id'],'title':v['title'],'kind':v.get('kind'),'related':v.get('related'),'evidence':[{'broker':s.get('broker'),'date':s.get('date'),'claim':s.get('comparison',{'statement':s.get('block',v['statement'])})} for s in v['sources']]} for v in reversed(state['views'])]
   response,_=completion(CONFIG,prompt,user_text=json.dumps({'topic':topic,'old':previous,'new':comparisons},ensure_ascii=False))
   items=parse_content(response)['items']
   from .storage import write_json
   write_json(package/'runs/knowledge-comparison.json',{'raw_response':response,'items':items})
  else:items=[{'index':i,'kind':'new','existing_id':None,'reason':'首篇研报观点'} for i in range(len(claims))]
  if sorted(i['index'] for i in items)!=list(range(len(claims))):raise ValueError('增量比较未覆盖全部观点')
  ids={v['id'] for v in state['views']}
  for i in items:
   if i['kind'] not in ('new','duplicate','support','conflict','update'):raise ValueError('未知增量类型')
   if i['kind']!='new' and i['existing_id'] not in ids:raise ValueError('不存在的旧观点引用')
  settings=read_json(package/'runs/library-options.json')
  report_name=settings.get('report_name') or label(identity(package))
  rid=re.sub(r'[<>:"/\\|?*]', ' ', report_name).strip().rstrip('.') or uuid.uuid4().hex[:12]
  if (target/'研报'/rid).exists():rid+=' '+fingerprint[:8]
  target.mkdir(parents=True,exist_ok=True)
  emit('knowledge-publish',phase='working',detail='保存观点、券商日期与证据链接')
  copy_report(package,target,rid,obsidian_only=state.get('obsidian_only',False))
  report_root=target/'研报'/rid
  original=package/'00-source/original.pdf'
  if original.exists():
   (report_root/'附件').mkdir(parents=True,exist_ok=True)
   shutil.copy2(original,report_root/'附件/原研报.pdf')
  for item in items:
   c=claims[item['index']];source={'claim_index':item['index'],'report':rid,'path':f'研报/{rid}/首页.md','anchors':c.get('source_anchors',[]),'statement':c['statement']}
   source.update(identity(package))
   source['comparison']=comparisons[item['index']]
   home=(report_root/'首页.md').read_text(encoding='utf-8-sig')
   heading='## '+c['title']+'\n'
   section=home.split(heading,1)[1].split('\n## ',1)[0] if heading in home else c['statement']
   source['block']=section.strip()
   source['charts']='\n'.join(line for line in section.splitlines() if ('卡片/原图/' in line or '卡片/原表/' in line or line.lstrip().startswith('!')))
   if item['kind'] in ('duplicate','support'):
    next(v for v in state['views'] if v['id']==item['existing_id'])['sources'].append(source)
   else:state['views'].append({'id':uuid.uuid4().hex[:12],'title':c['title'],'statement':c['statement'],'sources':[source],'related':item['existing_id'],'kind':item['kind']})
   state['changes'].append({**item,'report':rid})
  home=(report_root/'首页.md').read_text(encoding='utf-8-sig')
  errors=home.split('## 错误汇总\n',1)[1].split('\n## ',1)[0].strip() if '## 错误汇总\n' in home else ''
  state['reports'].append({'id':rid,'hash':fingerprint,'identity':identity(package),'name':report_name,'errors':errors,'package':os.path.relpath(package,target).replace('\\','/')})
  if os.environ.get('DSH_MODEL_URL'):
   from .knowledge_digest import consolidate
   state.pop('digest_error',None)
   try:consolidate(target,state,CONFIG)
   except Exception as exc:
    state['digest_error']=str(exc)
    emit('knowledge-condense',phase='partial',detail='精简未完成，已保留原分析：'+str(exc))
  temp=meta.with_suffix('.tmp');temp.write_text(json.dumps(state,ensure_ascii=False,indent=2),encoding='utf-8');os.replace(temp,meta)
  render_overview(target,state,items,claims)
  return {'destination':str(target),'changes':items,'views':len(state['views']),
          **({'partial':True,'digest_error':state['digest_error']} if state.get('digest_error') else {})}

def copy_report(package,target,rid,obsidian_only=False):
  shutil.copytree(package/'40-obsidian',target/'研报'/rid,dirs_exist_ok=True,
                  ignore=shutil.ignore_patterns('*.html') if obsidian_only else None)
  report_root=target/'研报'/rid
  # Obsidian wiki targets are vault-relative; each report needs its own prefix.
  for relative in (package/'40-obsidian').rglob('*.md'):
   note=report_root/relative.relative_to(package/'40-obsidian')
   text=note.read_text(encoding='utf-8-sig')
   def rebase(match):
    inner=match[1];dest=inner.split('|',1)[0].split('#',1)[0]
    if not dest:return match[0]
    resolved=report_root/dest
    if resolved.is_file() or resolved.with_suffix('.md').is_file():return '[['+f'研报/{rid}/'+inner+']]'
    return match[0]
   note.write_text(re.sub(r'\[\[([^\]]+)\]\]',rebase,text),encoding='utf-8')
  home=report_root/'首页.md'
  if home.exists():home.write_text('[[首页|知识库首页]]\n\n'+home.read_text(encoding='utf-8'),encoding='utf-8')
  for relative in (package/'40-obsidian').rglob('*.canvas'):
   canvas=report_root/relative.relative_to(package/'40-obsidian')
   value=read_json(canvas)
   for node in value.get('nodes',[]):
    if node.get('type')=='file' and node.get('file'):node['file']=f'研报/{rid}/'+node['file']
   canvas.write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8')


def refresh_library_render(target,packages):
 """Refresh derived pages without changing saved semantic merge decisions or calling a model."""
 from .export import render
 from .report_identity import identity
 target=Path(target)
 with LOCK:
  meta=target/'.research-library.json';state=read_json(meta)
  by_hash={input_fingerprint(Path(p)/'00-source'):Path(p) for p in packages}
  prepared=[]
  # Resolve every saved viewpoint before changing any delivered pages.
  for report in state['reports']:
   package=by_hash[report['hash']]
   claims=read_json(package/'20-extraction/report-analysis.json')['candidate']['claims']
   sources=[]
   for view in state['views']:
    for source in view['sources']:
     if source['report']!=report['id']:continue
     matches=[i for i,c in enumerate(claims) if c['statement']==source['statement'] and c.get('source_anchors',[])==source.get('anchors',[])]
     index=source.get('claim_index')
     if index not in matches:
      if len(matches)!=1:raise ValueError('无法唯一定位原观点，未覆盖已有知识库')
      index=matches[0]
     sources.append((source,index))
   prepared.append((report,package,claims,sources))
  for report,package,claims,sources in prepared:
   errors=render(package)
   if errors:raise ValueError('导出链接检查未通过：'+str(errors))
   copy_report(package,target,report['id'])
   home=(target/'研报'/report['id']/'首页.md').read_text(encoding='utf-8-sig')
   report['identity']=identity(package)
   report['errors']=home.split('## 错误汇总\n',1)[1].split('\n## ',1)[0].strip() if '## 错误汇总\n' in home else ''
   for source,index in sources:
    heading='## '+claims[index]['title']+'\n'
    section=home.split(heading,1)[1].split('\n## ',1)[0] if heading in home else claims[index]['statement']
    source.update(identity(package),claim_index=index,block=section.strip(),charts='\n'.join(line for line in section.splitlines() if '卡片/原图/' in line or '卡片/原表/' in line or line.lstrip().startswith('!')))
  latest=state['reports'][-1]['id']
  items=[item for item in state['changes'] if item['report']==latest]
  render_overview(target,state,items,prepared[-1][2])
  temp=meta.with_suffix('.tmp');temp.write_text(json.dumps(state,ensure_ascii=False,indent=2),encoding='utf-8');os.replace(temp,meta)
  return {'reports':len(state['reports']),'views':len(state['views'])}


def render_overview(target,state,items,claims):
 from .report_identity import label
 target=Path(target)
 latest=state.get('reports',[])[-1]['id'] if len(state.get('reports',[]))>1 else None
 lines=['# '+state['topic'],'','[[研报索引|研报]] · [[信息贡献|信息贡献]]','','## 错误汇总','']
 found=False
 for report in state['reports']:
  for line in report.get('errors','').splitlines():
   if line.startswith('- '):lines.append(line);found=True
 if not found:lines.append('暂未发现数值错误。')
 lines+=['','## 核心观点','']
 def content(source,fallback=''):
  block=source.get('block',fallback)
  block=re.sub(r'(?m)^(?:研报出处|相关研报)：[^\n]*\n?', '',block)
  block=re.sub(r'(?m)^\[\[[^\n]*\|证据与限制\]\]\s*$', '',block)
  return block.strip()
 from .knowledge_digest import reading_views,paragraph
 for v in reading_views(state):
  lines.extend(['### '+v['title'],'','相关研报：'+'；'.join(dict.fromkeys(f"[[{s['path']}|{label(s)}]]" for s in v['sources'])),''])
  if 'digest' in v:
   digest=state['reading_digest']
   if digest.get('version')==2:
    lines.extend([paragraph(v['digest'],digest['catalog']),''])
   else:
    lines.extend([paragraph(v['digest']),''])
    from .library_evidence import evidence_sections
    lines.extend(evidence_sections(target,v['sources']))
   continue
  groups={}
  for source in v['sources']:groups.setdefault(source['report'],[]).append(source)
  seen_evidence=set()
  for group_index,sources in enumerate(groups.values()):
   paragraphs=[];evidence=[];seen_paragraphs=set()
   for source in sources:
    decision=next((x.get('kind') for x in state.get('changes',[]) if x.get('report')==source['report'] and x.get('index')==source.get('claim_index')),None)
    block=content(source,v['statement']) if group_index==0 or decision=='support' else source.get('charts','')
    for paragraph in re.split(r'\n\s*\n',block):
     paragraph=paragraph.strip()
     if not paragraph:continue
     # Link-only evidence belongs once at the end of this report contribution.
     if re.fullmatch(r'(?:!?\[\[[^\]]+\]\]|[\s·；-])+',paragraph):
      for match in re.finditer(r'!?\[\[([^\]]+)\]\]',paragraph):
       target_key=match[1].split('|',1)[0]
       if target_key not in seen_evidence:evidence.append(match[0]);seen_evidence.add(target_key)
      continue
     key=re.sub(r'\s+','',paragraph)
     if key not in seen_paragraphs:paragraphs.append(paragraph);seen_paragraphs.add(key)
   if not paragraphs and not evidence:continue
   if group_index:lines.extend(['','补充解释与证据 · '+label(sources[0]),''])
   fresh=sources[0]['report']==latest
   if fresh:lines.extend(['> [!最新加入] 本次新增内容','>'])
   contribution=['\n\n'.join(paragraphs),'',' · '.join(evidence)]
   if fresh:contribution=['\n'.join('> '+line for line in part.split('\n')) for part in contribution]
   lines.extend(contribution)
  lines.append('')
 (target/'首页.md').write_text('\n'.join(lines),encoding='utf-8')
 # Keep the old filename as a navigation alias, not a competing knowledge view.
 if not state.get('obsidian_only'):
  (target/'知识库总览.md').write_text('# 知识库\n\n[[首页|打开知识库首页]]\n',encoding='utf-8')
 else:
  for name in ('首页.html','知识库总览.html','信息贡献.html'):(target/name).unlink(missing_ok=True)
  alias=target/'知识库总览.md'
  if alias.exists() and alias.read_text(encoding='utf-8')=='# 知识库\n\n[[首页|打开知识库首页]]\n':alias.unlink()
 from .information_contribution import render_contribution
 render_contribution(target,state)
 from .reader_selection import publish_selection
 selection=publish_selection(target,state)
 from .reader import browser_pages
 notes=[target/name for name in ('首页.md','知识库总览.md','信息贡献.md')]
 if selection:
  notes=[target/name for name in selection['kept'] if name.endswith('.md')]
 else:
  for report in state.get('reports',[]):notes.extend((target/'研报'/report['id']).rglob('*.md'))
 if not state.get('obsidian_only'):browser_pages(target,notes=notes)
 from .reading_checks import check_reading
 check_reading(target,state)


def process_library(data):
 from .pdf_converter import convert
 from .local_selection import stage_md
 from .ingest import import_report
 from .pipeline import run_package
 if not os.environ.get('DSH_MODEL_URL'):raise RuntimeError('DSH DeepSeek尚未连接')
 if data.get('action') in ('refresh','consolidate','remove_reports'):
  target=Path(data['output_dir']).resolve()
  with LOCK:
   state=read_json(target/'.research-library.json')
   result={}
   if data.get('action')=='remove_reports':
    removed=set(data.get('report_ids',[]));known={r['id'] for r in state['reports']}
    if not removed or not removed<=known:raise ValueError('请选择库中已有的研报')
    if removed==known:raise ValueError('撤回后至少保留一篇研报')
    for rid in removed:
     folder=(target/'研报'/rid).resolve()
     if folder.parent!=(target/'研报').resolve():raise ValueError('研报目录越界')
     if folder.exists():shutil.rmtree(folder)
    state['reports']=[r for r in state['reports'] if r['id'] not in removed]
    for view in state['views']:view['sources']=[s for s in view['sources'] if s['report'] not in removed]
    state['views']=[v for v in state['views'] if v['sources']]
    retained={v['id'] for v in state['views']}
    for view in state['views']:
     if view.get('related') not in retained:view['related']=None
    state['changes']=[c for c in state['changes'] if c['report'] not in removed]
    state.pop('reading_digest',None)
    cache=target/'.research-cache/reader-records.json'
    if cache.exists():
     saved=read_json(cache);prefixes=tuple('研报/'+rid+'/' for rid in removed)
     saved['notes']={k:v for k,v in saved['notes'].items() if not k.startswith(prefixes)}
     saved['managed']=[k for k in saved['managed'] if not k.startswith(prefixes)]
     cache.write_text(json.dumps(saved,ensure_ascii=False,indent=2),encoding='utf-8')
    (target/'.research-library.json').write_text(json.dumps(state,ensure_ascii=False,indent=2),encoding='utf-8')
   if data.get('action') in ('consolidate','remove_reports'):
    from .report_identity import refresh_library_identity
    refresh_library_identity(target,state)
    from .knowledge_digest import consolidate
    from .library_sources import update_quarter_sources
    source_updates=update_quarter_sources(target,state,CONFIG) if data.get('recheck_sources',True) else []
    if 'obsidian_only' in data:state['obsidian_only']=bool(data['obsidian_only'])
    result=consolidate(target,state,CONFIG)
    result['source_updates']=source_updates
    meta=target/'.research-library.json';temp=meta.with_suffix('.tmp')
    temp.write_text(json.dumps(state,ensure_ascii=False,indent=2),encoding='utf-8');os.replace(temp,meta)
   emit('knowledge-publish',phase='working',detail='更新知识库首页、增量标记和信息贡献页面')
   render_overview(target,state,[],[])
  return {'destination':str(target),'views':len(state['views']),'reports':len(state['reports']),
          'action':data['action'],**result}
 identifier=uuid.uuid4().hex;topic=data['topic'].strip();mode=data['mode']
 if not topic:raise ValueError('请填写公司、股票或领域')
 if mode not in ('new','extend'):raise ValueError('未知知识库模式')
 parent=Path(data['output_dir']).resolve()
 name=str(data.get('library_name') or topic).strip()
 target=parent if mode=='extend' else (parent/name).resolve()
 if mode=='new' and (target.parent!=parent or target==parent):raise ValueError('知识库名称需为单个文件夹名称')
 if mode=='extend':
  if not (target/'.research-library.json').is_file():raise ValueError('请选择本插件创建的已有知识库')
  if read_json(target/'.research-library.json')['topic']!=topic:raise ValueError('主题与已有知识库不一致')
 saved=read_json(target/'.research-library.json') if mode=='extend' else {}
 recorded_work=saved.get('work_root')
 work_root=Path(data.get('work_root') or (target/recorded_work if recorded_work else target.parent/'.处理记录')).resolve()
 source=Path(data['input_path']).resolve()
 original_pdf=source if data['input_kind']=='pdf' else None
 if data['input_kind']=='pdf':
  emit('pdf-convert',phase='working',detail='使用已打包的转换模块生成Markdown和附件')
  source=convert(source,Path(data.get('md_dir') or work_root/'解析文件').resolve()/(source.stem+'_'+identifier[:8]))/'report.md'
 elif data['input_kind']!='md':raise ValueError('请选择PDF或MD')
 # Keep intermediate evidence alongside the selected output, including on external disks.
 work_root.mkdir(parents=True,exist_ok=True)
 if os.name=='nt' and work_root.name.startswith('.'):
  import ctypes
  flags=ctypes.windll.kernel32.GetFileAttributesW(str(work_root))
  if flags!=-1:ctypes.windll.kernel32.SetFileAttributesW(str(work_root),flags|2)
 staged=stage_md(source,work_root/'md-imports'/identifier/source.stem)
 fingerprint=input_fingerprint(staged)
 if mode=='extend' and any(r['hash']==fingerprint for r in read_json(target/'.research-library.json')['reports']):
  return {'destination':str(target),'duplicate':True,'changes':[],'detail':'这份研报已在知识库中，无需重复分析'}
 from .personal_skills import SELECTION
 from .storage import write_json
 if data.get('resume_package'):
  package=Path(data['resume_package']).resolve()
  if not package.is_relative_to((work_root/'artifacts').resolve()):raise ValueError('续跑目录必须位于本次工作目录内')
  if input_fingerprint(package/'00-source')!=fingerprint:raise ValueError('续跑研报内容不一致')
  if read_json(package/'runs/selected-skills.json')!=(SELECTION.get() or []):raise ValueError('续跑研究方法已改变，请新建任务')
 else:package=import_report(staged,work_root/'artifacts','r001',output_name='DSH-'+identifier)
 if original_pdf:shutil.copy2(original_pdf,package/'00-source/original.pdf')
 write_json(package/'runs/input-fingerprint.json',{'sha256':fingerprint})
 write_json(package/'runs/selected-skills.json',SELECTION.get() or [])
 write_json(package/'runs/library-options.json',{'obsidian_only':data.get('obsidian_only',True),'reader_language':'zh-CN','report_name':(original_pdf or Path(data['input_path'])).stem,'work_root':os.path.relpath(work_root,target).replace('\\','/')})
 from .report_identity import extract,bind_metadata,refresh_saved_identity
 if not (package/'20-extraction/report-identity.json').exists():extract(package,CONFIG)
 else:refresh_saved_identity(package)
 bind_metadata(package)
 run_package(package,{**CONFIG,'source_cache_dir':str(work_root/'cache/source-documents')},source.name)
 result=publish(package,target,topic,mode,fingerprint)
 result['package']=str(package)
 result['library_path']=str(target)
 result['next_import']={'mode':'extend','output_dir':str(target),'topic':topic}
 return result
