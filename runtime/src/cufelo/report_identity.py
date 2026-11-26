"""Report attribution extracted by DSH with verbatim evidence."""
import json,re
from datetime import date
from .storage import read_json,write_json
from .gateway import completion,parse_content

def normalized_date(value):
 text=str(value)
 match=re.search(r'(\d{4})[-/年.\s]+(\d{1,2})[-/月.\s]+(\d{1,2})',text)
 parts=tuple(map(int,match.groups())) if match else None
 if not parts:
  months={name:i for i,name in enumerate(('jan','feb','mar','apr','may','jun','jul','aug','sep','oct','nov','dec'),1)}
  # English report dates may be day-month-year or month-day-year, even after
  # whitespace normalization during verbatim binding. Ignore surrounding times.
  month=r'(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)'
  match=re.search(r'(\d{1,2})[\s-]*'+month+r'[\s,-]*(\d{4})',text,re.I)
  if match:parts=(int(match[3]),months[match[2][:3].lower()],int(match[1]))
  else:
   match=re.search(month+r'[\s-]*(\d{1,2})(?:st|nd|rd|th)?[\s,\-]*(\d{4})',text,re.I)
   if match:parts=(int(match[3]),months[match[1][:3].lower()],int(match[2]))
 if not parts:return ''
 try:return date(*parts).isoformat()
 except ValueError:return ''

def bind_candidate(text,candidate):
 # Ignore Markdown emphasis/spacing, retaining an exact original span as evidence.
 def ignored(value,i):
  return value[i].isspace() or value[i] in '*_' or (value[i]=='\\' and i+1<len(value) and value[i+1] in '$%[]()#|')
 positions=[i for i,c in enumerate(text) if not ignored(text,i)]
 normalized=''.join(text[i] for i in positions)
 result={}
 for field in ('broker','date','company','ticker'):
  value=candidate.get(field,'');quote=candidate.get(field+'_quote','')
  needle=''.join(c for i,c in enumerate(quote) if not ignored(quote,i)) if isinstance(quote,str) else ''
  start=normalized.find(needle) if needle else -1
  valid=isinstance(value,str) and bool(value) and start>=0
  if field=='date' and valid:
   value=normalized_date(value)
   valid=bool(value) and value==normalized_date(needle)
  result[field]=value if valid else ''
  result[field+'_quote']=text[positions[start]:positions[start+len(needle)-1]+1] if valid else ''
 return result

def refresh_saved_identity(package):
 path=package/'20-extraction/report-identity.json'
 if not path.exists():return
 record=read_json(path)
 if not record.get('raw_response'):return
 candidate=bind_candidate((package/'00-source/report.md').read_text(encoding='utf-8-sig'),parse_content(record['raw_response']))
 if candidate!=record.get('candidate'):
  record['previous_binding']=record.get('candidate');record['candidate']=candidate
  write_json(path,record)

def extract(package,config):
 text=(package/'00-source/report.md').read_text(encoding='utf-8-sig')
 response,_=completion(config,'从研报原文识别发布券商、研报发布日期（不是引用财报日期）、本研报研究的公司与股票代码（不是引用的其他公司）。返回JSON：{"broker":"", "date":"", "company":"", "ticker":"", "broker_quote":"原文连续摘录", "date_quote":"原文连续摘录", "company_quote":"原文连续摘录", "ticker_quote":"原文连续摘录"}。行业报告无单一公司时company和ticker留空。未知留空，不猜测。',user_text=text)
 candidate=parse_content(response)
 result=bind_candidate(text,candidate)
 write_json(package/'20-extraction/report-identity.json',{'candidate':result,'raw_response':response})
 return result

def bind_metadata(package):
 """Carry source-backed company identity into financial-source discovery."""
 path=package/'00-source/import-manifest.json';manifest=read_json(path)
 metadata=manifest.setdefault('metadata',{});value=identity(package)
 text=(package/'00-source/report.md').read_text(encoding='utf-8-sig')
 # Compatible with earlier identity records: use an explicit company/ticker heading.
 header=re.search(r'(?m)^\s*(?:#+\s*)?([^\n()（）]+?)\s*[（(](\d{6})[）)]\s*$',text.replace('**',''))
 if header:
  value={**value,'company':value.get('company') or header[1].strip(),'ticker':value.get('ticker') or header[2]}
 for field in ('company','ticker'):
  if value.get(field) and not metadata.get(field):metadata[field]=value[field]
 if value.get('date') and not metadata.get('published_at'):metadata['published_at']=value['date']
 if metadata.get('published_at'):
  metadata['published_at']=normalized_date(metadata['published_at']) or metadata['published_at']
 if metadata.get('company') and not metadata.get('subject'):metadata['subject']=metadata['company']
 write_json(path,manifest)

def identity(package):
 path=package/'20-extraction/report-identity.json'
 return read_json(path)['candidate'] if path.exists() else {}

def label(value):
 return (value.get('broker') or '券商未明确')+' · '+(value.get('date') or '发布日期未明确')

def refresh_library_identity(root,state):
 """Rebind saved host answers before comparison; update managed attribution only."""
 from pathlib import Path
 from .reader_selection import read_store,store_path
 root=Path(root);store=read_store(root);changed=False
 for report in state.get('reports',[]):
  if not report.get('package'):continue
  package=(root/report['package']).resolve()
  marker=package/'runs/input-fingerprint.json'
  if not marker.is_file() or read_json(marker).get('sha256')!=report.get('hash'):continue
  previous=report.get('identity',{})
  refresh_saved_identity(package);bind_metadata(package)
  current=identity(package)
  if current==previous:continue
  report['identity']=current;changed=True
  old,new='研报出处：'+label(previous),'研报出处：'+label(current)
  for view in state.get('views',[]):
   for source in view['sources']:
    if source['report']==report['id']:
     source.update(current)
     if source.get('block'):source['block']=source['block'].replace(old,new)
  prefix='研报/'+report['id']+'/'
  for name,text in list(store['notes'].items()):
   if not name.startswith(prefix) or old not in text:continue
   store['notes'][name]=text.replace(old,new)
   path=(root/name).resolve()
   if path.is_relative_to(root.resolve()) and path.is_file():
    existing=path.read_text(encoding='utf-8-sig')
    path.write_text(existing.replace(old,new),encoding='utf-8')
 if changed:write_json(store_path(root),store)
 return changed
