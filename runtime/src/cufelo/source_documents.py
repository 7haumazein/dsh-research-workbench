"""Market-specific discovery and shared, cached original-document parsing."""
import concurrent.futures
import io
import http.cookiejar
import html
import json
import os
import re
import time
import urllib.parse
import urllib.request
from datetime import date, datetime
from html.parser import HTMLParser

from .storage import ROOT, digest, now, read_json, write_json, project_path, stored_path


def raw_document_path(doc):
    from pathlib import PureWindowsPath, Path
    saved=doc.get('raw_path','')
    if PureWindowsPath(saved).is_absolute() or saved.startswith('/'):
        if Path(saved).is_file():return Path(saved)
        return ROOT/'workspace/cache/source-documents'/PureWindowsPath(saved).name
    return project_path(saved)


class Page(HTMLParser):
    def __init__(self):
        super().__init__(); self.parts=[]; self.links=[]; self.hidden=0; self.href=None; self.label=[]
    def handle_starttag(self, tag, attrs):
        attrs=dict(attrs)
        if tag in ('script','style','noscript'): self.hidden+=1
        if tag=='a': self.href=attrs.get('href'); self.label=[]
        if tag in ('p','div','tr','h1','h2','h3','br','li'): self.parts.append('\n')
        if tag in ('td','th'): self.parts.append(' | ')
    def handle_endtag(self, tag):
        if tag in ('script','style','noscript'): self.hidden=max(0,self.hidden-1)
        if tag=='a' and self.href:
            self.links.append((self.href,''.join(self.label))); self.href=None
        if tag in ('p','div','tr','h1','h2','h3','li'): self.parts.append('\n')
    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)
            if self.href:self.label.append(data)


def host_allowed(url, hosts):
    u=urllib.parse.urlparse(url)
    return u.scheme in ('https','http') and not u.username and any(u.hostname==h or (u.hostname or '').endswith('.'+h) for h in hosts)


def fetch(url, config, hosts):
    if not host_allowed(url,hosts):raise ValueError('Source outside configured publisher hosts')
    class Redirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            if not host_allowed(newurl,hosts):raise ValueError('Redirect outside publisher hosts')
            return super().redirect_request(req,fp,code,msg,headers,newurl)
    headers={'User-Agent':os.environ.get('CUFELO_SOURCE_USER_AGENT','Mozilla/5.0 CUFELO research tool'), 'Accept':'text/html,application/pdf,application/json,*/*', 'Referer':urllib.parse.urljoin(url,'/')}
    opener=urllib.request.build_opener(Redirect,urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    request=urllib.request.Request(url,headers=headers)
    try:response=opener.open(request,timeout=config['timeout_seconds'])
    except urllib.error.HTTPError as exc:
        if exc.code!=307 or exc.headers.get('Location')!=url:raise
        response=opener.open(request,timeout=config['timeout_seconds'])
    with response:
        raw=response.read(config['max_bytes']+1)
        if len(raw)>config['max_bytes']:raise ValueError('Document byte budget exceeded')
        return raw,response.geturl(),response.headers.get_content_type()


def issuer_for(point, config):
    from .source_markets import market_for
    return market_for(point,config.get('_metadata',{}),config.get('issuers',[]))


def parse_document(raw, url, content_type, issuer):
    sid='S-'+digest(raw)[:16]; pages=[]; links=[]
    if raw.startswith(b'%PDF'):
        from pypdf import PdfReader
        reader=PdfReader(io.BytesIO(raw))
        for n,page in enumerate(reader.pages,1):pages.append((n,page.extract_text(extraction_mode='layout') or ''))
        media='pdf'
    elif 'json' in content_type:
        data=json.loads(raw)
        if 'facts' in data:
            # SEC companyfacts are actual structured observations, not search summaries.
            # Keep units, period dates, filing date, form and accession for every row.
            for taxonomy,concepts in data['facts'].items():
                for concept,info in concepts.items():
                    if not re.search(r'Revenue|SalesRevenue|GrossProfit|NetIncome|ProfitLoss|EarningsPerShare|OperatingIncome|CashFlow|NetCashProvidedByUsedInOperating',concept):continue
                    for unit,observations in info.get('units',{}).items():
                        for fact in observations:
                            if fact.get('end','')<'2022-01-01':continue
                            start,end=fact.get('start'),fact.get('end')
                            if not start or not end:continue
                            days=(date.fromisoformat(end)-date.fromisoformat(start)).days
                            period=None
                            if 80<=days<=100 and end[5:] in ('03-31','06-30','09-30','12-31'):
                                period=end[:4]+'-Q'+str((int(end[5:7])+2)//3)
                            elif 350<=days<=380 and start[5:]=='01-01' and end[5:]=='12-31':period=end[:4]
                            if not period:continue
                            label=info.get('label') or re.sub(r'(?<=[a-z])(?=[A-Z])',' ',concept)
                            text=f"{data.get('entityName',issuer['name'])}\n{label} | {fact['val']} | unit: {unit} | period: {period}\n"
                            text+=json.dumps({'taxonomy':taxonomy,'concept':concept,**fact},ensure_ascii=False)
                            pages.append((None,text))
        else:pages=[(None,raw.decode('utf-8'))]
        media='json'
    else:
        parser=Page();parser.feed(raw.decode('utf-8',errors='replace'))
        text=''.join(parser.parts)
        text=re.sub(r'[ \t\r\f\v]+',' ',text)
        text=re.sub(r'\n\s*\n+','\n',text)
        pages=[(None,text)];links=[{'url':urllib.parse.urljoin(url,u),'title':t.strip()} for u,t in parser.links];media='html'
    identity_text=' '.join(text for _,text in pages[:3])
    # Preserve literal release dates when present. Unknown dates remain unknown.
    release=re.search(r'(?m)^\s*(20\d{2}-\d{2}-\d{2})\s*$',identity_text)
    publication_date=release[1] if release else None
    if not publication_date and media=='html':
        released=re.search(r'\b(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d{1,2}),?\s+(20\d{2})',identity_text,re.I)
        if released:
            months='january february march april may june july august september october november december'.split()
            publication_date=f'{released[3]}-{months.index(released[1].lower())+1:02d}-{int(released[2]):02d}'
    identity_supported=any(re.sub(r'\s+','',a.lower()) in re.sub(r'\s+','',identity_text.lower()) for a in issuer['aliases'] if a)
    if issuer.get('cik') and 'sec.gov' in (urllib.parse.urlparse(url).hostname or '') and '/Archives/edgar/data/' in url:
        identity_supported=('/data/'+str(int(issuer['cik']))+'/') in url
    version_month=re.search(r'/reports/(20\d{2}-\d{2})/',url)
    cover=re.search(r'(?<!半)年度报告\s*(20\d{2})|(20\d{2})\s*年?\s*年度报告',identity_text)
    report_period=next((g for g in cover.groups() if g),None) if cover else None
    if not cover:
        cover=re.search(r'20\d{2}\s*年?\s*第?[一二三四1234]\s*季度报告|20\d{2}\s*年?\s*半年度报告',identity_text)
        if cover:
            from .source_check import period_key
            report_period=period_key(cover[0])
    chunks=[]
    for page,text in pages:
        # Overlap preserves headings at boundaries; each source is parsed once.
        for offset in range(0,len(text),4800):
            segment=text[max(0,offset-600):offset+5400].strip()
            if segment:
                filed=re.search(r'"filed":\s*"(\d{4}-\d{2}-\d{2})"',segment) if media=='json' else None
                chunks.append({'id':sid+'-c'+str(len(chunks)+1),'page':page,'text':segment,
                               'published_at':filed[1] if filed else publication_date})
    return {'id':sid,'url':url,'publisher':issuer['name'],'host':urllib.parse.urlparse(url).hostname,
            'media':media,'sha256':digest(raw),'accessed_at':now(),'chunks':chunks,'links':links,
            'identity_supported':identity_supported,'publication_date':publication_date,'source_kind':issuer.get('source_kind','issuer_filing'),
            'report_period':report_period,'report_period_quote':cover[0] if cover else None,
            'report_period_chunk':chunks[0]['id'] if report_period and chunks else None,
            'version_month':version_month[1] if version_month else None,'parser_version':7}


class Documents:
    def __init__(self,config):
        self.config=config;self.cache=project_path(config.get('cache_dir') or 'workspace/cache/source-documents');self.cache.mkdir(parents=True,exist_ok=True)
        self.started=time.monotonic();self.queries=0;self.accesses=0;self.events=[];self.loaded={};self.publications={};self.library={}
        index=ROOT/'workspace/source-library/index.json'
        self.library_entries=read_json(index) if index.exists() else []
    def remaining(self):return self.config['total_seconds']-(time.monotonic()-self.started)
    def load(self,url,issuer,snapshot=None):
        if url in self.loaded:return self.loaded[url]
        if url in self.library:
            entry=self.library[url];path=project_path(entry['local_file']);raw=path.read_bytes()
            if digest(raw)!=entry['sha256']:raise ValueError('Saved source differs from its download receipt')
            owner=issuer if entry.get('kind')=='issuer_filing' else {**issuer,'aliases':[entry['publisher'],*issuer['aliases']]}
            doc=parse_document(raw,url,'text/html' if path.suffix=='.html' else 'application/pdf',owner)
            doc.update(raw_path=stored_path(path),publication_date=entry.get('published'),source_kind=entry.get('kind'),
                       primary_publisher=entry.get('primary_publisher',entry['publisher']),independence_group=entry.get('independence_group'))
            doc['publisher']=entry['publisher']
            for chunk in doc['chunks']:chunk['published_at']=entry.get('published')
            self.loaded[url]=doc
            write_json(self.cache/(digest(url.encode())+'.json'),doc)
            return doc
        key=digest(url.encode());path=self.cache/(key+'.json')
        def remember(doc):
            published=self.publications.get(url)
            if published and not doc.get('publication_date'):
                doc['publication_date']=published
                for chunk in doc['chunks']:
                    if not chunk.get('published_at'):chunk['published_at']=published
                doc['publication_date_origin']='official_announcement_index'
                write_json(path,doc)
            return doc
        doc=read_json(path) if path.exists() else snapshot
        if doc and doc.get('raw_path'):
            relative=stored_path(raw_document_path(doc))
            if relative!=doc['raw_path']:
                doc['raw_path']=relative
                if path.exists():write_json(path,doc)
        if doc and time.time()-datetime.fromisoformat(doc['accessed_at']).timestamp()<self.config['cache_hours']*3600:
            if doc.get('parser_version')==7:
                if doc.get('raw_path') and digest(raw_document_path(doc).read_bytes())!=doc['sha256']:
                    raise ValueError('Saved source differs from its parsed evidence')
                doc['cache_hit']=True;self.loaded[url]=remember(doc);return doc
            saved=raw_document_path(doc)
            if saved.is_file():
                updated=parse_document(saved.read_bytes(),doc['url'],'application/json' if doc['media']=='json' else 'text/html',issuer)
                updated['raw_path']=stored_path(saved);updated['accessed_at']=doc['accessed_at'];write_json(path,updated);updated['cache_hit']=True;self.loaded[url]=remember(updated);return updated
        hosts=issuer['hosts']+self.config['markets'][issuer['market']]['hosts']
        raw,actual,ctype=fetch(url,self.config,hosts)
        doc=parse_document(raw,actual,ctype,issuer)
        rawpath=self.cache/(key+('.pdf' if doc['media']=='pdf' else '.bin'));rawpath.write_bytes(raw)
        doc['raw_path']=stored_path(rawpath);write_json(path,doc);self.loaded[url]=remember(doc);return doc
    def search(self,query):
        if self.queries>=self.config['max_queries'] or self.remaining()<=0:return []
        self.queries+=1
        key=digest(('search-v2:'+query).encode());path=self.cache/('query-'+key+'.json')
        if path.exists() and time.time()-path.stat().st_mtime<self.config['cache_hours']*3600:
            value=read_json(path);self.events.append({'query':query,'cache_hit':True,'candidates':value});return value
        keyvalue=os.environ.get('CUFELO_BRAVE_API_KEY','')
        try:
            if keyvalue:
                url='https://api.search.brave.com/res/v1/web/search?'+urllib.parse.urlencode({'q':query,'count':6})
                req=urllib.request.Request(url,headers={'X-Subscription-Token':keyvalue,'Accept':'application/json'})
                # Never forward search credentials on redirects.
                class NoRedirect(urllib.request.HTTPRedirectHandler):
                    def redirect_request(self,*args):return None
                with urllib.request.build_opener(NoRedirect).open(req,timeout=self.config['timeout_seconds']) as r:data=json.load(r)
                results=[{'url':v['url'],'title':v.get('title','')} for v in data.get('web',{}).get('results',[])]
            else:
                url='https://html.duckduckgo.com/html/?'+urllib.parse.urlencode({'q':query})
                with urllib.request.urlopen(urllib.request.Request(url,headers={'User-Agent':'Mozilla/5.0'}),timeout=self.config['timeout_seconds']) as r:raw=r.read(1000000).decode('utf-8',errors='replace')
                results=[]
                for tag,title in re.findall(r'<a\b([^>]*class="[^"]*result__a[^"]*"[^>]*)>(.*?)</a>',raw,re.S):
                    href=re.search(r'href="([^"]+)"',tag)
                    if not href:continue
                    url=html.unescape(href[1]);url=urllib.parse.parse_qs(urllib.parse.urlparse(url).query).get('uddg',[url])[0]
                    results.append({'url':url,'title':html.unescape(re.sub('<[^>]+>','',title))})
            write_json(path,results);self.events.append({'query':query,'status':'searched','candidates':results});return results
        except Exception as exc:
            self.events.append({'query':query,'status':'unavailable','error':type(exc).__name__});return []
    def discover(self,points):
        issuer=issuer_for(points[0],self.config);market=self.config['markets'][issuer['market']]
        hints=' '.join(p.get('period','') for p in points)
        years=re.findall(r'(?:19|20)\d{2}',hints)
        short=re.findall(r'(?:[1-4]Q|Q[1-4])(\d{2})',hints,re.I)
        year=max(years) if years else ('20'+max(short) if short else str(time.localtime().tm_year))
        q=re.search(r'([1-4])Q|Q([1-4])',hints,re.I);quarter=next(g for g in q.groups() if g) if q else '4'
        urls=[r.format(year=year,quarter=quarter) for r in issuer['roots']]
        hints=' '.join(p.get('metric','')+' '+p.get('quote','')+' '+p.get('declared_source','') for p in points)
        saved=[]
        for entry in self.library_entries:
            text=entry.get('title','')+' '+entry.get('publisher','')
            relevant=any(a and a in text for a in issuer['aliases'])
            relevant|=bool(entry.get('kind')=='research_institute' and any(w in hints and w in text for w in ('云计算','通信','汽车','钢铁')))
            title_years=set(re.findall(r'(?:19|20)\d{2}',entry.get('title','')))
            if years and title_years and not any(y in title_years or str(int(y)+1) in title_years for y in years):continue
            if relevant and (not self.config.get('_as_of') or not entry.get('published') or entry['published']<=self.config['_as_of']):
                self.library[entry['url']]=entry;urls.append(entry['url']);saved.append(entry['url'])
        if saved:
            issuer['hosts']=list(dict.fromkeys(issuer['hosts']+[urllib.parse.urlparse(u).hostname for u in urls]))
            self.events.append({'status':'saved_material_candidates','urls':urls})
            return issuer,urls
        if issuer.get('venue')=='publisher':
            terms=' '.join(dict.fromkeys(p['metric'] for p in points))
            query=issuer['name']+' '+year+' '+terms
            candidates=[]
            for host in issuer['hosts'][:2]:
                candidates.extend(r['url'] for r in self.search(query+' site:'+host) if r.get('url') and host_allowed(r['url'],issuer['hosts']))
            return issuer,list(dict.fromkeys(candidates+urls))
        if issuer['market']=='CN' and issuer.get('code') and self.remaining()>0:
            from .source_markets import official_announcements
            self.queries+=1
            periods=[p.get('period','') for p in points]
            key=digest(json.dumps([issuer['code'],years,periods,self.config.get('_as_of'),issuer.get('venue')]).encode())
            cached=self.cache/('announcements-'+key+'.json')
            try:
                if cached.exists() and time.time()-cached.stat().st_mtime<self.config['cache_hours']*3600:
                    candidates=read_json(cached)
                else:
                    candidates=official_announcements(issuer,years,self.config.get('_as_of'),min(self.config['timeout_seconds'],self.remaining()),periods)
                    write_json(cached,candidates)
                candidates=sorted(candidates,key=lambda c:(not any(y in c['title'] for y in years),'半年度' in c['title'],'摘要' in c['title']))
                self.publications.update({c['url']:c['published_at'] for c in candidates if c.get('published_at')})
                self.events.append({'adapter':issuer.get('venue'),'query':issuer['code']+' 年度报告','status':'searched','candidates':candidates})
                urls.extend(c['url'] for c in candidates)
                if urls:return issuer,list(dict.fromkeys(urls))
            except Exception as exc:self.events.append({'adapter':issuer.get('venue'),'status':'unavailable','error':type(exc).__name__+': '+str(exc)[:150]})
        # Previously saved actual candidate URLs are handled by the caller too.
        query=f"{issuer['name']} {year} {market['query_suffix']}"
        financial=any(re.search(r'收入|利润|毛利|现金|每股|revenue|income|margin|eps',p.get('metric',''),re.I) for p in points)
        preferred=([h for h in market['hosts'] if h!='stats.gov.cn'] if financial else market['hosts'])
        for h in issuer['hosts'][:1]+preferred[:(2 if issuer['market']=='CN' else 1)]:
            urls += [r['url'] for r in self.search(query+' site:'+h) if r.get('url')]
        hosts=issuer['hosts']+market['hosts']
        return issuer,list(dict.fromkeys(u for u in urls if host_allowed(u,hosts)))
    def read_many(self,urls,issuer):
        allowed=list(dict.fromkeys(urls))[:max(0,self.config['max_documents']-self.accesses)]
        if self.remaining()<=0:return []
        self.accesses+=len(allowed);docs=[]
        def one(url):
            try:return self.load(url,issuer)
            except Exception as exc:return {'failed_url':url,'error':type(exc).__name__}
        with concurrent.futures.ThreadPoolExecutor(max_workers=self.config['workers']) as pool:
            from .progress import emit
            futures={pool.submit(one,url):index for index,url in enumerate(allowed)}
            completed={}
            for future in concurrent.futures.as_completed(futures):
                doc=future.result();completed[futures[future]]=doc
                emit('verify-sources',phase='working',detail=f"读取 {issuer['name']} 原始材料：已处理 {len(completed)}/{len(allowed)} 份",current=len(completed),total=len(allowed))
            for index in sorted(completed):
                doc=completed[index]
                if 'id' in doc:docs.append(doc)
                else:self.events.append(doc)
        return docs


def relevant_chunks(documents,points,limit,as_of=None):
    from .source_check import metric_key, METRICS, period_key
    words=set(re.findall(r'[a-z]{3,}|\d{4}', ' '.join(p.get('metric','')+' '+p.get('period','') for p in points).lower()))
    ranked=[];per_point={p['id']:[] for p in points}
    for doc in documents:
        if as_of and doc.get('version_month') and doc['version_month']>as_of[:7]:continue
        for chunk in doc['chunks']:
            if as_of and chunk.get('published_at') and chunk['published_at']>as_of:continue
            text=chunk['text'].lower();score=sum(text.count(w) for w in words)
            score+=10*sum(str(p['value']).rstrip('0').rstrip('.') in text for p in points if p.get('value'))
            score+=8*bool(re.search(r'gross margin|net revenue|net sales|earnings per|营业收入|归属于',text))
            if score:ranked.append((score,doc['id'],chunk))
            for p in points:
                key=metric_key(p['metric'])
                if key!='other' and re.search(METRICS[key],text,re.I):
                    target=re.sub(r'\D','',p.get('period',''))
                    year=target[:4] if len(target)>=4 and target[:2]=='20' else ('20'+target[-2:] if len(target)==3 else '')
                    specific=score+20*bool(year and year in text)+100*bool(period_key(p.get('period',''))==doc.get('report_period'))
                    terms=re.findall(r'[A-Za-z][A-Za-z-]{2,}',p.get('metric','')+' '+p.get('quote',''))
                    specific+=30*sum(term.lower() in text for term in terms if term.lower() not in ('revenue','income','gross','margin'))
                    per_point[p['id']].append((specific,doc['id'],chunk))
    ranked.sort(key=lambda r:r[0],reverse=True)
    chosen=[];seen=set()
    for candidates in per_point.values():
        candidates.sort(key=lambda r:r[0],reverse=True)
        for entry in candidates[:max(1,limit//max(1,len(points)))]:
            if entry[2]['id'] not in seen:chosen.append(entry);seen.add(entry[2]['id'])
    for entry in ranked:
        if len(chosen)>=limit:break
        if entry[2]['id'] not in seen:chosen.append(entry);seen.add(entry[2]['id'])
    return [{'source_id':sid,**c} for _,sid,c in chosen[:limit]]
