"""Application market adapters; independent of Codex and shared by CLI/web."""
import http.cookiejar
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from datetime import date

from .storage import ROOT, read_json, write_json


def market_for(point, metadata, issuers):
    subject=point.get('subject','')
    for issuer in issuers:
        if any(a.lower() in subject.lower() for a in issuer['aliases']):
            return dict(issuer)
    hints=point.get('_source_hints','')+' '+point.get('declared_source','')+' '+point.get('metric','')
    for route in metadata.get('_source_publishers',[]):
        if any(a in subject or a in hints for a in route['aliases']+route.get('keywords',[])):
            return dict(route,market='CN',code=None,venue='publisher')
    company=metadata.get('company','')
    ticker=str(metadata.get('ticker',''))
    chinese=bool(re.search(r'[\u4e00-\u9fff]',subject))
    company_point=bool(company and (subject in company or company in subject))
    us_ticker=company_point and bool(re.search(r'\.(?:US|O|N|NASDAQ|NYSE)$',ticker,re.I))
    market='US' if us_ticker else ('CN' if chinese else 'US')
    code=re.search(r'\d{6}',ticker) if company_point else None
    venue='NEEQ' if code and ('.NQ' in ticker.upper() or '.OC' in ticker.upper()) else 'A'
    return {'name':company if company_point else subject,'aliases':list(dict.fromkeys([subject]+([company] if company_point else []))),'market':market,'venue':venue,
            'code':code[0] if code else None,'hosts':[],'roots':[]}


def verification_prompt(market):
    shared=(ROOT/'prompts/verify-source-v1.md').read_text(encoding='utf-8')
    adapter=(ROOT/f'prompts/source-markets/{market.lower()}.md').read_text(encoding='utf-8')
    return shared+'\n\n'+adapter


def official_announcements(issuer, years, as_of, timeout, periods=None):
    """Query publication indexes, never treat the index as evidence for a value."""
    code=issuer.get('code')
    if not code:return []
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),
                                     urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    year=max(years) if years else (as_of[:4] if as_of else str(date.today().year))
    start=f'{min(years)}-01-01' if years else (f'{year}-01-01' if year else '2000-01-01')
    end=as_of or f'{int(year)+1}-12-31'
    interim=bool(re.search(r'Q[1-4]|[1-4]Q|季度|半年度|H[12]', ' '.join(periods or []),re.I))
    if issuer.get('venue')=='NEEQ':
        endpoint='https://www.neeq.com.cn/disclosureInfoController/companyAnnouncement.do'
        params={'companyCd':code,'page':0,'type':1,'isNewThree':1,'startTime':start,
                'endTime':end,'keyword':'报告' if interim else '年度报告','xxfcbj[]':'3',
                'noticeType[]':'5','disclosureType[]':'5'}
        referer='https://www.neeq.com.cn/disclosure/announcement.html'
    else:
        directory=ROOT/'workspace/cache/source-documents/cninfo-securities.json'
        if directory.exists():securities=read_json(directory)
        else:
            with opener.open(urllib.request.Request('https://www.cninfo.com.cn/new/data/szse_stock.json',headers={'User-Agent':'Mozilla/5.0'}),timeout=timeout) as response:
                securities=json.load(response)['stockList']
            write_json(directory,securities)
        security=next((s for s in securities if s['code']==code),{})
        endpoint='https://www.cninfo.com.cn/new/hisAnnouncement/query'
        params={'stock':code+','+security.get('orgId',''),'tabName':'fulltext','pageSize':30,'pageNum':1,
                'column':'sse' if code.startswith('6') else 'szse',
                'searchkey':'','category':('category_ndbg_szsh;category_bndbg_szsh;category_sjdbg_szsh;category_yjdbg_szsh;' if interim else 'category_ndbg_szsh;'),'plate':'',
                'seDate':start+'~'+end,'isHLtitle':'true','sortName':'','sortType':''}
        referer='https://www.cninfo.com.cn/'
    encoded=urllib.parse.urlencode(params)
    request=urllib.request.Request(endpoint+'?'+encoded if issuer.get('venue')=='NEEQ' else endpoint,
                                   data=None if issuer.get('venue')=='NEEQ' else encoded.encode(),
                                   headers={'User-Agent':'Mozilla/5.0','Referer':referer,'X-Requested-With':'XMLHttpRequest'})
    # NEEQ supplies a site cookie and asks for the identical request again.
    try:response=opener.open(request,timeout=timeout)
    except urllib.error.HTTPError as exc:
        if exc.code!=307:raise
        response=opener.open(request,timeout=timeout)
    with response:raw=response.read().decode('utf-8')
    if raw.startswith('null('):raw=raw[5:raw.rfind(')')]
    data=json.loads(raw)
    if issuer.get('venue')=='NEEQ':
        rows=data[0].get('listInfo',{}).get('content',[])
        results=[{'url':urllib.parse.urljoin('https://www.neeq.com.cn',r['destFilePath']),
                  'title':r['disclosureTitle'],'published_at':r['publishDate']}
                 for r in rows if r.get('companyCd')==code]
    else:
        rows=data.get('announcements') or []
        results=[{'url':urllib.parse.urljoin('https://static.cninfo.com.cn/',r['adjunctUrl']),
                  'title':r['announcementTitle']} for r in rows if r.get('secCode')==code]
    return sorted(results,key=lambda r:(not any(y in r['title'] for y in years),'半年度' in r['title'],'摘要' in r['title']))
