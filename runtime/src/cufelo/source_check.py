"""Evidence-bound verification. Models transcribe; Decimal owns all arithmetic."""
import json
import re
import time
from decimal import Decimal, ROUND_HALF_UP

from .gateway import completion, parse_content
from .progress import emit
from .source_documents import Documents, host_allowed, issuer_for, relevant_chunks
from .storage import ROOT, digest, now, read_json, write_json, write_text

VERSION='source-check-v4-optional-context'
METRICS={
 'revenue':r'\brevenue\b|\bsales\b|营业收入|营收',
 'total_operating_revenue':r'营业总收入',
 'gross_profit':r'gross profit|毛利(?!率)',
 'gross_margin':r'gross (?:profit )?margin|毛利率',
 'net_income_parent':r'(?:profit|income).*attributable|归母|归属(?:于|母公司)',
 'adjusted_net_income':r'adjusted.*(?:profit|income)|扣非',
 'adjusted_net_income_parent':r'adjusted.*attributable|扣非.*(?:归母|归属于)|(?:归母|归属于).*扣非',
 'net_income':r'net (?:profit|income)|净利润',
 'operating_income':r'operating (?:profit|income)|营业利润',
 'net_margin':r'net (?:profit )?margin|净利润率|净利率',
 'operating_margin':r'operating (?:profit )?margin|营业利润率|经营利润率',
 'operating_cash_flow':r'(?:cash.*operat|operat.*cash)|经营.*现金',
 'free_cash_flow':r'free cash flow|自由现金流',
 'capex':r'capex|capital expend|资本开支|购建固定资产、无形资产和其他长期资产支付',
 'utilization':r'utili[sz]ation|产能利用率',
 'eps':r'\beps\b|earnings per|每股收益|每股净利润',
 'cost':r'cost of (?:revenue|sales)|营业成本',
 'shares':r'total shares|总股本|普通股股本',
 'research_expense':r'research.*expense|研发费用(?!率)',
 'research_ratio':r'研发费用率|研发.*占.*收入',
 'segment_revenue':r'分部.*收入|业务.*(?:收入|营收)|系统集成.*收入',
 'market_size':r'market size|市场规模',
 'assets':r'total assets|资产总计|资产总额|^资产合计$',
 'liabilities':r'total liabilities|负债合计|负债总额',
 'leverage':r'资产负债率|liabilit.*asset.*ratio',
 'ownership':r'持股|股权比例|ownership',
}


def metric_key(label):
    label=str(label or '')
    if label in METRICS:return label
    if re.search(r'\byoy\b|\bqoq\b|growth|增速|增长率',label,re.I):return 'other'
    # More specific concepts must win over their substrings.
    for key in ('leverage','ownership','eps','assets','liabilities','total_operating_revenue','adjusted_net_income_parent','adjusted_net_income','net_income_parent','gross_margin','gross_profit','net_margin','operating_cash_flow','free_cash_flow','operating_margin','operating_income','net_income','capex','utilization','research_ratio','research_expense','segment_revenue','cost','shares','market_size','revenue'):
        if re.search(METRICS[key],label,re.I):return key
    return 'other'


def period_key(text):
    s=str(text).upper().replace(' ','')
    fiscal='FY' in s
    canonical=re.fullmatch(r'(?:FY)?20\d{2}-YTD-Q[1-4]',s)
    if canonical:return s
    dated=re.search(r'(20\d{2})[年/-](\d{1,2})[月/-](\d{1,2})',s)
    if dated:return dated[1]+'-Q'+str((int(dated[2])+2)//3)
    half=re.search(r'(?:1H|H1)(\d{2,4})|(20\d{2}).*?(?:上半年|半年度|1[-—至]6月|[-/]?H1)',s)
    if half:
        year=half[1] or half[2];return ('20'+year if len(year)==2 else year)+'-YTD-Q2'
    chinese=re.search(r'(20\d{2}).*?第?([一二三四1234])季度',s)
    if chinese:return chinese[1]+'-Q'+str('一二三四'.index(chinese[2])+1 if chinese[2] in '一二三四' else chinese[2])
    months=re.search(r'(20\d{2}).*?1[-—至](3|9|12)月',s)
    if months:return months[1]+('-YTD' if months[2]!='3' else '')+'-Q'+str(int(months[2])//3)
    m=re.search(r'([1-4])Q(\d{2,4})|Q([1-4])(?:FY)?(\d{2,4})|(20\d{2})[-/]?Q([1-4])',s)
    if m:
        if m[1]:q,y=m[1],m[2]
        elif m[3]:q,y=m[3],m[4]
        else:y,q=m[5],m[6]
        if len(y)==2:y='20'+y
        return ('FY' if fiscal else '')+y+('-YTD' if any(x in s for x in ('YTD','9M','6M','累计')) else '')+'-Q'+q
    m=re.search(r'(20\d{2})',s)
    return ('FY' if fiscal else '')+m[1] if m else None


def period_supported(period,quote):
    if period_key(quote)==period and not (not re.search(r'Q[1-4]',period) and re.search(r'quarter|季度|Q[1-4]|[1-4]Q',quote,re.I)):return True
    year=re.search(r'20\d{2}',period)
    if not year or year[0] not in quote:return False
    q=re.search(r'Q([1-4])',period)
    if not q:return not re.search(r'quarter|季度|Q[1-4]|[1-4]Q',quote,re.I)
    words={'1':'first','2':'second','3':'third','4':'fourth'}
    match=bool(re.search(r'Q'+q[1]+r'|'+q[1]+r'Q|'+words[q[1]]+r'\s+quarter',quote,re.I))
    cumulative=bool(re.search(r'nine months|six months|year.to.date|YTD|累计',quote,re.I))
    if cumulative!=('YTD' in period):return False
    if ('FY' in period)!=bool(re.search(r'fiscal|\bFY\b',quote,re.I)):return False
    return match


def unit_key(text):
    s=str(text or '').lower().replace(' ','').replace(',','')
    if s in ('shares','tonnes','kilometres'):return s,Decimal(1)
    if s in ('pp','百分点'):return 'percentage_points',Decimal(1)
    for token,kind in [('股','shares'),('吨','tonnes'),('公里','kilometres'),('倍','multiple')]:
        if s.endswith(token) and not (token=='股' and ('/' in s or '每' in s)):
            return kind,Decimal(10)**(8 if '亿' in s else 6 if '百万' in s else 4 if '万' in s else 0)
    if s in ('percent','%','pct') or '%' in s or re.search(r'percent|百分',s):return 'percent',Decimal(1)
    currency=next((c for c,pattern in [('TWD',r'twd|nt\$|ntd'),('USD',r'us\$|usd|u\.s\.|美元'),('HKD',r'hk\$|hkd|港元'),('EUR',r'eur|欧元'),('CNY',r'cny|rmb|人民币')] if re.search(pattern,s)),None)
    if not currency and '元' in s:currency='CNY'
    if not currency:return None,None
    if 'share' in s or '每股' in s or '/股' in s:return currency+'_per_share',Decimal(1)
    scale=Decimal(1)
    if '万亿' in s:scale=Decimal(10)**12
    elif '千亿' in s:scale=Decimal(10)**11
    elif re.search(r'billion|bn\b|_billion|十亿',s):scale=Decimal(10)**9
    elif re.search(r'million|mn\b|_million|百万',s):scale=Decimal(10)**6
    elif '亿' in s or '_yi' in s:scale=Decimal(10)**8
    elif '万' in s or '_wan' in s:scale=Decimal(10)**4
    elif '千' in s or 'thousand' in s:scale=Decimal(10)**3
    return currency,scale


def decimal(value):
    s=str(value).strip().replace(',','').replace('，','').replace('%','').replace('％','').replace('−','-').replace('（','(').replace('）',')')
    if s.startswith('(') and s.endswith(')'):s='-'+s[1:-1]
    if not re.fullmatch(r'-?\d+(?:\.\d+)?',s):raise ValueError('Not a literal numeric transcription')
    return Decimal(s)


def compare_values(point,raw,source_unit):
    punit,pscale=unit_key(point['unit']);sunit,sscale=unit_key(source_unit)
    if metric_key(point.get('metric',''))=='eps' and punit and punit!='percent' and not punit.endswith('_per_share'):
        punit+='_per_share'
    if not punit or punit!=sunit:return {'status':'needs_clarification','reason':'币种或单位口径无法对齐'}
    a=decimal(point['value']);b=decimal(raw)*sscale/pscale
    literal=str(point.get('quote',''))
    numbers=re.findall(r'-?\d+(?:,\d{3})*(?:\.\d+)?',literal)
    tokens=[n.replace(',','') for n in numbers if decimal(n)==a]
    token=min(tokens,key=len) if tokens else str(point['value'])
    places=len(token.split('.')[1]) if '.' in token else 0
    step=Decimal(1).scaleb(-places)
    source_places=max(0,-decimal(raw).as_tuple().exponent)
    source_step=Decimal(1).scaleb(-source_places)*sscale/pscale
    rounded=b.quantize(step,rounding=ROUND_HALF_UP)
    calculation={'source_value':raw,'source_unit':source_unit,'report_unit':point['unit'],
                 'converted_value':str(b),'formula':'source_value * source_scale / report_scale',
                 'source_scale':str(sscale),'report_scale':str(pscale),'rounding':'ROUND_HALF_UP','report_decimals':places}
    from .verification_math import Interval
    source_interval=Interval.printed(b,source_step);report_interval=Interval.printed(a,step)
    calculation.update(source_interval=source_interval.values(),report_interval=report_interval.values(),difference=str(a-b))
    if re.search(r'(?:约|近|大约|超|逾|超过)\s*'+re.escape(token),literal):
        return {'status':'precision_limited','reason':'研报为约数，保留原始值对照','calculation':calculation}
    if source_step>step:
        # Coarser evidence cannot prove a finer report digit, even when rounded values agree.
        agrees=(a/source_step).quantize(Decimal(1),rounding=ROUND_HALF_UP)==(b/source_step).quantize(Decimal(1),rounding=ROUND_HALF_UP)
        return {'status':'precision_limited' if agrees else 'difference','reason':'原材料披露精度较低' if agrees else '数值有差异，需核对材料版本', 'calculation':calculation}
    status='matched' if rounded==a else ('precision_limited' if source_interval.overlaps(report_interval) else 'difference')
    return {'status':status,'reason':'数值与披露精度一致' if status=='matched' else '披露区间相交，不能确认更细精度' if status=='precision_limited' else '数值有差异，需核对材料版本', 'calculation':calculation}


def required_facets(point):
    text=point.get('metric','')+' '+point.get('quote','')
    basis='non-GAAP' if re.search(r'non[- ]?gaap|adjusted',text,re.I) else ('GAAP' if re.search(r'\bGAAP\b',text,re.I) else ('IFRS' if re.search(r'\bIFRS\b',text,re.I) else 'unknown'))
    eps='diluted' if re.search(r'diluted|稀释',text,re.I) else ('basic' if re.search(r'basic|基本每股',text,re.I) else 'unknown')
    scope='parent' if re.search(r'母公司(?:报表|口径|利润表|资产负债表|现金流量表)|parent.only',text,re.I) else ('consolidated' if re.search(r'consolidated|合并(?:报表|口径|利润表|资产负债表|现金流量表|营业|净利润)',text,re.I) else 'unknown')
    return {'basis':basis,'eps_basis':eps,'scope':scope}


def table_context(full,quote,raw):
    """Read aligned PDF/HTML table headers above the selected value, rather than demand a self-contained sentence."""
    offset=full.find(quote)+quote.find(raw)
    line_start=full.rfind('\n',0,offset)+1
    line_end=full.find('\n',offset)
    current=full[line_start:line_end if line_end!=-1 else len(full)]
    if not re.search(r' {2,}|\|',current):return {}
    column=offset-line_start
    lines=full[:line_start].splitlines()[-18:]
    context={}
    for line in reversed(lines):
        relative=list(re.finditer(r'本报告期末|本报告期|上年同期|上年度末|上年度|本期末|本期|本年度',line))
        if len(relative)>=2:
            selected=min(relative,key=lambda m:abs(m.start()-column))
            context['relative_period']='previous' if selected[0].startswith('上') else 'current'
            break
        if 'unit' not in context:
            units=list(re.finditer(r'\bUSD\b|\bNTD\b|\bTWD\b|\bCNY\b|\bRMB\b|\bHKD\b|%',line))
            if len(units)>=2 and re.fullmatch(r'[\sA-Za-z%()（）|/]+',line):
                selected=min(units,key=lambda m:abs(m.start()-column))
                context['unit']=selected[0];context['unit_header']=line.strip()
        if 'period' not in context:
            periods=list(re.finditer(r'20\d{2}\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日|20\d{2}[-/]\d{1,2}[-/]\d{1,2}|[1-4]Q\s*20\d{2}|20\d{2}[- ]?Q[1-4]|20\d{2}',line))
            if len(periods)>=2 and re.fullmatch(r'[\s\dQqFYfy年月日季度()（）|./:\-]+',line):
                selected=min(periods,key=lambda m:abs(m.start()-column))
                context['period']=period_key(selected[0]);context['period_header']=line.strip()
    return context


def bind_item(point,item,chunks,documents):
    if item.get('derivation'):
        from .source_derivations import bind_derivation
        return bind_derivation(point,item,chunks,documents)
    if not item.get('source_id'):return {'status':'insufficient','reason':str(item.get('reason','未定位到支持本项的原文'))[:300]}
    c=chunks.get(item.get('chunk_id'));doc=documents.get(item['source_id'])
    if not c or not doc or c['source_id']!=doc['id']:raise ValueError('Source/chunk binding mismatch')
    # Reinterpret cached cover metadata using the saved literal cover text.
    cover_text='\n'.join(x.get('text','') for x in doc.get('chunks',[])[:2])
    cover=re.search(r'20\d{2}\s*年?\s*(?:半年度|第?[一二三四1234]\s*季度)报告',cover_text)
    if cover:doc={**doc,'report_period':period_key(cover[0]),'report_period_quote':cover[0]}
    if doc.get('identity_supported') is False:raise ValueError('Source issuer identity not supported')
    quote=item.get('quote','');full=c['text']
    if not quote.strip() or quote not in full:raise ValueError('Quote is not a literal source span')
    raw=item.get('value_text','');decimal(raw)
    # PDF extraction can concatenate two comma-grouped monetary columns.
    # Separate only complete two-decimal amounts for matching; retain the
    # untouched literal quote and document as evidence.
    def numeric_columns(text):
        return re.sub(r'(\d{1,3}(?:,\d{3})+\.\d{2})(?=\d{1,3}(?:,\d{3})+\.\d{2})',r'\1 ',text)
    numeric_pattern=r'(?<![\d.])'+re.escape(raw)+r'(?![\d.])'
    if not re.search(numeric_pattern,numeric_columns(quote)):raise ValueError('Value is not in cited metric row')
    rows=[line for line in quote.splitlines() if re.search(numeric_pattern,numeric_columns(line))]
    actual=metric_key(' '.join(rows));expected=metric_key(point['metric'])
    if expected=='revenue' and re.search(r'业务|分部',point['subject']):expected='segment_revenue'
    if expected=='research_ratio' and actual=='research_expense' and '占营业收入' in full and '比重' in full and '%' in raw:
        actual='research_ratio'
    context_quote=item.get('metric_quote','')
    if actual=='other' and expected=='ownership' and context_quote and context_quote in full and metric_key(context_quote)=='ownership':
        entity=item.get('entity_quote','')
        core=re.sub(r'直接|间接|持股比例|持股|股权比例|控股子公司|对|的','',point['metric'])
        core=re.sub(r'[^\u4e00-\u9fffA-Za-z0-9]','',core)
        if entity and entity in quote and (entity in point['metric'] or (core and core in entity)):actual='ownership'
    notes=[]
    if expected=='other' or actual!=expected:notes.append('指标名称或定义尚未对应')
    period=period_key(item.get('period'));pq=item.get('period_quote') or '';uq=item.get('unit_quote') or ''
    table=table_context(full,quote,raw)
    if table.get('relative_period') and doc.get('report_period'):
        base=period_key(doc['report_period_quote']) if doc.get('report_period_quote') else period_key(doc['report_period'])
        table['period']=base if table['relative_period']=='current' else str(int(base[:4])-1)+base[4:]
    cover_period=pq==doc.get('report_period_quote') and doc.get('report_period')==period
    if not pq or (pq not in full and not cover_period):notes.append('期间证据未明确')
    context_periods={period_key(m[0]) for m in re.finditer(r'[1-4]Q\d{2,4}|Q[1-4]\s*20\d{2}|20\d{2}-Q[1-4]',full,re.I)}
    annual_current=(cover_period or pq.strip() in ('本期','本期数','本报告期','报告期','报告期内','本年','本年度','期末','报告期末')) and doc.get('report_period')==period
    if not period_supported(period or '',pq) and table.get('period')!=period and not annual_current and not (period in context_periods and re.search(r'quarter|季度',pq,re.I)):
        notes.append('期间未明确')
    if table.get('period') and table['period']!=period:
        notes.append('原表期间与所选期间不同')
    undated_ownership=expected=='ownership' and period_key(point['period']) is None
    if period_key(point['period'])!=period and not undated_ownership:notes.append('研报与来源期间未对应')
    unit_context=None
    if uq and uq not in full and c.get('page'):
        preceding=next((previous for previous in doc['chunks'] if previous.get('page')==c['page']-1 and uq in previous['text']),None)
        if preceding and re.search(r'单位|dollars|USD|CNY|RMB',uq,re.I):unit_context={'quote':uq,'page':preceding['page'],'chunk_id':preceding['id']}
    if not uq or (uq not in full and not unit_context):notes.append('单位证据未明确')
    suffix=quote[quote.find(raw)+len(raw):]
    scale_word=re.match(r'\s*(million|billion|万\s*元|亿\s*元|百万\s*元|万亿\s*元)',suffix,re.I)
    su,ss=unit_key(item.get('unit',''));eu,es=unit_key(uq+' '+(scale_word[0] if scale_word else ''))
    if su in ('shares','tonnes','kilometres','multiple','percentage_points'):eu,es=unit_key(uq)
    # Currency may be written in heading and scale separately; both must occur in the same literal unit span.
    if not su or su!=eu or ss!=es:notes.append('单位或换算口径未明确')
    if table.get('unit') and unit_key(table['unit'])[0]!=(su or '').replace('_per_share',''):
        notes.append('表头币种或百分比口径不同')
    if expected=='eps' and su and not su.endswith('_per_share'):notes.append('每股单位未明确')
    facets={}
    for key,value in required_facets(point).items():
        field={'basis':'basis_quote','eps_basis':'eps_quote','scope':'scope_quote'}[key]
        observed=item.get(key,'unknown');span=item.get(field,'')
        if observed!='unknown' and (not span or span not in full):
            if value!='unknown':notes.append('会计口径证据未明确')
            item[key]='unknown';observed='unknown'
        if observed!='unknown':
            patterns={'GAAP':r'(?<!non-)(?<!non )\bGAAP\b','non-GAAP':r'non[- ]?gaap|adjusted','IFRS':r'\bIFRS\b','basic':r'basic|基本','diluted':r'diluted|稀释','consolidated':r'consolidated|and subsidiaries|合并','parent':r'parent|母公司'}
            if not re.search(patterns.get(observed,r'(?!)'),span,re.I):
                if value!='unknown':notes.append('会计口径未明确')
                observed='unknown'
        facets[key]=observed
        if (value!='unknown' and observed!=value) or (expected=='eps' and key=='eps_basis' and value=='unknown'):
            notes.append('会计口径或每股收益口径未对应')
        if key=='basis' and value=='unknown' and observed=='non-GAAP':
            notes.append('来源为调整后口径')
    cash_outflow=expected=='capex' and decimal(point['value'])<0 and decimal(raw)>0 and bool(re.search(r'支付|cash.*(?:paid|purchase)',quote,re.I))
    comparison=compare_values(point,('-'+raw) if cash_outflow else raw,item.get('unit') or '')
    if cash_outflow and comparison.get('calculation'):
        comparison['calculation'].update(source_value=raw,formula='-source_value * source_scale / report_scale',sign_convention='研报将资本支出按现金流出列为负数，公告将支付金额列为正数')
    if point.get('value_quality')=='approximate_from_image':
        comparison.update(status='precision_limited',reason='已找到对应原始披露；研报图像为估读，保留准确原值供对照')
    if notes or comparison['status']=='needs_clarification':
        comparison.update(numeric_status=comparison['status'],status='source_located',reason='已找到原文依据',metadata_notes=list(dict.fromkeys(notes)),match_scope='numeric_only')
    # Optional metadata never hides a real original quote or prevents export.
    return {**comparison,'source_id':doc['id'],'chunk_id':c['id'],'page':c.get('page'),'quote':quote,
            'source_kind':doc.get('source_kind','issuer_filing'),'primary_publisher':doc.get('primary_publisher',doc.get('publisher','')),
            'independence_group':doc.get('independence_group',doc['id']),
            'source_value':raw,'source_unit':item.get('unit') or '未明确','period':period,'metric_key':expected,
            'period_quote':pq,'unit_quote':uq,'unit_context':unit_context,'table_context':table,'source_published_at':c.get('published_at'),
            'report_period_quote':doc.get('report_period_quote') if annual_current else None,
            'facets':facets,
            'limitations':['核对的是披露材料的一致性，不独立证明经营事实真实；材料修订与披露属性仍适用。']}


def fact_key(point):
    metric=metric_key(point['metric'])
    return (re.sub(r'\s+','',point.get('subject','')).lower(),metric if metric!='other' else point['metric'],
            period_key(point.get('period','')),point.get('unit'),point.get('value'),point.get('content_type'),
            tuple(sorted(required_facets(point).items())),point.get('value_quality'))


def select_points(output,limit,point_ids=None):
    points=[read_json(p) for p in sorted((output/'20-extraction/data-points').glob('D*.json'))]
    points=[p for p in points if p.get('record_status')=='active']
    if point_ids:return [p for p in points if p['id'] in point_ids][:limit]
    priority=set()
    path=output/'20-extraction/report-analysis.json'
    if path.exists():
        c=read_json(path).get('candidate',{})
        for claim in c.get('claims',[]):priority.update(claim.get('point_ids',[]))
    # Forecast attribution is local and must not consume the external lookup budget.
    forecasts=[p for p in points if p.get('content_type') in ('forecast','report_author_estimate') and p['id'] in priority]
    actuals=[p for p in points if p.get('content_type') not in ('forecast','report_author_estimate')]
    def score(p):return (metric_key(p['metric'])!='other',p.get('audit_origin')=='prose',p.get('audit_fact',False),p['id'] in priority,p.get('value_quality')=='exact',not p.get('figure_id'),p.get('content_type')=='actual')
    unique={}
    for p in sorted(actuals,key=score,reverse=True):unique.setdefault(fact_key(p),p)
    return list(unique.values())[:limit]+forecasts


def rebind_source_answers(output,model_config,point_ids=None):
    """Recheck saved per-point replies after parser fixes, independently of old batch packing."""
    runs=sorted((output/'runs/source-check').glob('*.json'),key=lambda p:p.stat().st_mtime,reverse=True)
    if not runs:return {}
    manifest=read_json(output/'00-source/import-manifest.json');metadata=manifest.get('metadata',{})
    as_of=metadata.get('published_at') or metadata.get('date')
    from .source_markets import verification_prompt
    prompt='\n'.join(verification_prompt(m) for m in ('CN','US'))
    points={p.stem:read_json(p) for p in (output/'20-extraction/data-points').glob('D*.json')}
    records={};documents={};done=set()
    for path in runs:
        run=read_json(path)
        if not run.get('raw_response') or run.get('model')!=model_config['model']:continue
        try:items=parse_content(run['raw_response']).get('items',[])
        except (ValueError,KeyError,TypeError):continue
        originals={p['id']:p for p in run['payload']['points']}
        for item in items:
            pid=item.get('point_id');point=points.get(pid)
            if not point or pid in done or (point_ids and pid not in point_ids):continue
            if point.get('record_status')!='active' or point.get('content_type')!='actual':continue
            original=originals.get(pid)
            current={k:point.get(k) for k in ('id','subject','metric','period','unit','value','quote')}
            if original!=current:
                previous=point.get('table_semantics_previous',{})
                normalized=dict(current,metric=previous.get('metric',current['metric']),unit=previous.get('unit',point.get('unit_normalization',{}).get('previous',current['unit'])))
                if original!=normalized:continue
            source_ids={entry.get('source_id') for entry in item.get('derivation',{}).get('inputs',[item])}-{None}
            try:
                from .source_documents import raw_document_path
                for sid in source_ids-documents.keys():
                    doc=read_json(output/f'20-extraction/sources/{sid}.json')
                    if doc.get('raw_path') and digest(raw_document_path(doc).read_bytes())!=doc['sha256']:raise ValueError('Source bytes changed')
                    documents[sid]=doc
                chunks={c['id']:{'source_id':sid,**c} for sid in source_ids for c in documents[sid]['chunks'] if not(as_of and c.get('published_at') and c['published_at']>as_of)}
                bound=bind_item(point,item,chunks,documents)
                if bound['status'] not in ('matched','difference','precision_limited','basis_differs','source_located'):continue
                if bound['status']=='source_located' and pid in records:continue
                fingerprint=digest(json.dumps({'point':{k:point.get(k) for k in ('subject','metric','period','unit','value','quote','content_type','value_quality')},'prompt':prompt,'version':VERSION,'model':model_config['model'],'as_of':as_of},sort_keys=True).encode())
                point['_check_fingerprint']=fingerprint
                result={'items':{}}
                save_result(output,point,{**bound,'run_id':run['id'],'rebound_saved_reply':True},result)
                records.update(result['items'])
                if bound['status']!='source_located':done.add(pid)
            except (ValueError,KeyError,TypeError,OSError,ArithmeticError):continue
    write_json(output/'runs/source-rebind-latest.json',{'items':records,'model_calls':0,'created_at':now()})
    return records


def check_sources(output,model_config,settings=None,point_ids=None,force=False):
    if not force:rebind_source_answers(output,model_config,point_ids)
    settings={**read_json(ROOT/'configs/source-check.json'),**(settings or {})}
    if model_config.get('source_cache_dir'):settings['cache_dir']=model_config['source_cache_dir']
    manifest_path=output/'00-source/import-manifest.json'
    metadata=read_json(manifest_path).get('metadata',{}) if manifest_path.exists() else {}
    metadata={**metadata,'_source_publishers':settings.get('publishers',[])}
    settings['_metadata']=metadata
    settings['_as_of']=metadata.get('published_at') or metadata.get('date')
    store=Documents(settings);points=select_points(output,settings['max_points'],point_ids)
    for p in points:
        if p.get('figure_id'):
            card=read_json(output/f"20-extraction/cards/{p['figure_id']}.json")
            p['_source_hints']=card.get('declared_source','')
    from .source_markets import verification_prompt
    prompt='\n'.join(verification_prompt(m) for m in ('CN','US'))
    config={**model_config,'timeout_seconds':settings['model_timeout_seconds'],'retries':0,'max_output_tokens':6000}
    if model_config.get('base_url')=='dsh://host':
        # This step locates quoted inputs; Decimal performs the numerical judgment.
        config.update(enable_thinking=False,timeout_seconds=max(180,config['timeout_seconds']))
    result={'schema_version':'1.0','version':VERSION,'started_at':now(),'selected':[p['id'] for p in points],
            'items':{},'issues':[],'model_calls':0,'cache_hits':0}
    emit('verify-sources',phase='working',detail='选择关键数据并读取原始材料',point_count=len(points))
    manifest_path=output/'00-source/import-manifest.json'
    as_of=settings['_as_of']
    groups={}
    for point in points:
        fingerprint=digest(json.dumps({'point':{k:point.get(k) for k in ('subject','metric','period','unit','value','quote','content_type','value_quality')},'prompt':prompt,'version':VERSION,'model':config['model'],'as_of':as_of},sort_keys=True).encode())
        previous=point.get('source_check',{})
        point['_check_fingerprint']=fingerprint
        if not force and previous.get('fingerprint')==fingerprint and previous.get('status') in ('matched','difference','precision_limited','basis_differs','source_located','author_estimate'):
            if previous.get('source_id'):
                old_doc=read_json(output/f"20-extraction/sources/{previous['source_id']}.json")
                try:doc=store.load(old_doc['url'],issuer_for(point,settings),snapshot=old_doc)
                except ValueError:
                    save_result(output,point,{'status':'unavailable','reason':'已保存材料与下载回执不一致','invalidate_saved_match':True},result)
                    continue
                except OSError:
                    # A temporary connection failure does not erase already-read supporting evidence.
                    doc=old_doc;store.loaded[old_doc['url']]=doc;store.events.append({'url':old_doc['url'],'status':'using_saved_material'})
                if doc['id']!=previous['source_id']:
                    groups.setdefault(issuer_for(point,settings)['name'],[]).append(point);continue
                write_json(output/f"20-extraction/sources/{doc['id']}.json",doc)
                chunk=next(c for c in doc['chunks'] if c['id']==previous['chunk_id'])
                cached={k:v for k,v in previous.items() if k not in ('id','checked_at','fingerprint','point_id')}
                cached['source_published_at']=chunk.get('published_at')
                save_result(output,point,cached,result)
            else:result['items'][point['id']]=previous
            result['cache_hits']+=1;continue
        if point.get('content_type') in ('forecast','report_author_estimate'):
            save_result(output,point,{'status':'author_estimate','reason':'作者预测/测算：出处为原研报，不使用后来实际值验证预测实现'},result)
            continue
        if point.get('content_type')!='actual':
            save_result(output,point,{'status':'needs_clarification','reason':'实际/预测口径尚未明确，保留原文证据'},result);continue
        issuer=issuer_for(point,settings);groups.setdefault(issuer['name'],[]).append(point)
    for name,group in groups.items():
        if store.remaining()<=0:
            for p in group:save_result(output,p,{'status':'unavailable','reason':'本次查源时间预算用完，可续跑'},result)
            continue
        issuer,urls=store.discover(group)
        call_prompt=verification_prompt(issuer['market'])
        emit('verify-sources',phase='working',detail='读取 '+name+' 原始发布材料',query_count=store.queries)
        # Root pages expose official PDF links. Reserve most document budget for those originals.
        roots=store.read_many(urls[:2],issuer)
        year_tokens=set(re.findall(r'20\d{2}', ' '.join(p['period'] for p in group)))
        year_tokens.update('20'+y for y in re.findall(r'[1-4]Q(\d{2})',' '.join(p['period'] for p in group)))
        links=[]
        hosts=issuer['hosts']+settings['markets'][issuer['market']]['hosts']
        for doc in roots:
            for link in doc['links']:
                text=(link['url']+' '+link['title']).lower()
                if host_allowed(link['url'],hosts) and re.search(r'\.pdf|news_read|earningsrelease|press.release',text):
                    score=3*sum(y in text for y in year_tokens)+8*bool(re.search(r'earning|financial|result|managementreport|fs_audited',text))+10*('.pdf' in text)
                    links.append((score,link['url']))
        links.sort(reverse=True)
        more=list(dict.fromkeys(u.split('#')[0] for _,u in links if u.split('#')[0] not in {d['url'].split('#')[0] for d in roots}))+urls[2:]
        if issuer.get('cik'):
            # Reserve a slot for SEC machine-readable originals, including accession/version fields.
            more.insert(0,'https://data.sec.gov/api/xbrl/companyfacts/CIK'+issuer['cik']+'.json')
        docs=roots+store.read_many(more,issuer)
        for doc in docs:write_json(output/f"20-extraction/sources/{doc['id']}.json",doc)
        from .financial_growth import financial_growth
        pending=[]
        for p in group:
            bound=financial_growth(p,docs)
            if bound:save_result(output,p,{**bound,'method':'comparative_financial_table'},result)
            else:pending.append(p)
        group=pending
        for start in range(0,len(group),settings['batch_size']):
            batch=group[start:start+settings['batch_size']]
            if store.remaining()<=0 or result['model_calls']>=settings['max_model_batches']:
                for p in batch:save_result(output,p,{'status':'unavailable','reason':'本次查询/调用预算用完，可续跑'},result)
                continue
            chunks=relevant_chunks(docs,batch,settings['max_chunks'],as_of)
            if not chunks:
                for p in batch:save_result(output,p,{'status':'insufficient','reason':'未读取到支持该项的原始材料'},result)
                continue
            payload={'points':[{k:p.get(k) for k in ('id','subject','metric','period','unit','value','quote')} for p in batch],
                     'sources':[{k:d.get(k) for k in ('id','publisher','url','media','report_period','report_period_quote')} for d in docs], 'chunks':chunks,
                     'market_rules':settings['markets'][issuer['market']], 'report_published_at':as_of}
            from .source_derivations import quarter_flow
            quarterly=[p['id'] for p in batch if quarter_flow(p)]
            if quarterly:
                payload['quarter_derivation_targets']=quarterly
                payload['quarter_derivation_instruction']='这些目标为单季流量金额。先分别查找本期累计与上一季度累计；两者存在时必须以cumulative_difference输出两个独立原文输入，不得仅返回半年/全年累计冒充目标出处。只有直接原文明确为目标单季时才可直接绑定。请同时检查一季报和半年报，不因某一份只有累计值就忽略另一份。没有两个输入时如实说明。'
            run_id='SC-'+digest(json.dumps(payload,sort_keys=True).encode())[:16]+'-'+str(time.time_ns())
            run={'id':run_id,'created_at':now(),'prompt_sha256':digest(call_prompt.encode()),'payload':payload,'model':config['model']}
            try:
                emit('verify-sources',phase='working',detail='核对 '+name+' 第 '+str(start//settings['batch_size']+1)+' 批数据')
                config['timeout_seconds']=max(1,min(settings['model_timeout_seconds'],int(store.remaining())))
                response_key=digest(json.dumps({'payload':payload,'prompt':call_prompt,'model':config['model']},sort_keys=True).encode())
                cache=output/f'20-extraction/source-response-cache/{response_key}.json'
                if not force and cache.exists():
                    raw=read_json(cache);result['cache_hits']+=1;run['response_cache_hit']=True
                else:
                    # Old successful HTTP replies can be rebound after a parser fix without another model request.
                    previous_runs=sorted((output/'runs/source-check').glob('*.json'),key=lambda p:p.stat().st_mtime,reverse=True)[:10]
                    raw=None
                    if not force:
                        for saved in previous_runs:
                            old=read_json(saved)
                            if old.get('payload')==payload and old.get('prompt_sha256')==run['prompt_sha256'] and old.get('model')==config['model'] and old.get('raw_response'):
                                raw=old['raw_response'];run['reused_run_id']=old['id'];result['cache_hits']+=1;break
                    if raw is None:
                        result['model_calls']+=1
                        raw,_=completion(config,call_prompt,user_text=json.dumps(payload,ensure_ascii=False))
                    write_json(cache,raw)
                run['raw_response']=raw
                candidate=parse_content(raw);items=candidate.get('items',[])
                by_id={}
                for item in items:
                    pid=item.get('point_id')
                    if pid in by_id:by_id[pid]=None
                    else:by_id[pid]=item
                for p in batch:
                    try:
                        item=by_id.get(p['id'])
                        if not item:raise ValueError('Missing or duplicate item')
                        bound=bind_item(p,item,{c['id']:c for c in chunks},{d['id']:d for d in docs})
                    except (ValueError,KeyError,TypeError) as exc:bound={'status':'insufficient','reason':'证据未通过绑定检查：'+str(exc)[:180]}
                    if bound.get('source_id') and bound.get('source_published_at') is None:
                        bound.setdefault('limitations',[]).append('未取得可确定的材料发布日期，历史版本时点尚未完全核实。')
                    save_result(output,p,{**bound,'run_id':run_id},result)
                run['status']='completed'
            except Exception as exc:
                run.update(status='unavailable',error=type(exc).__name__+': '+str(exc)[:200])
                result['issues'].append({'run_id':run_id,'error':run['error']})
                for p in batch:save_result(output,p,{'status':'unavailable','reason':'本批材料核对未完成，保留原研报证据','run_id':run_id},result)
            write_json(output/f'runs/source-check/{run_id}.json',run)
    checked={fact_key(p):p for p in points if p['id'] in result['items']}
    for path in (output/'20-extraction/data-points').glob('D*.json'):
        p=read_json(path)
        if p.get('record_status')!='active' or p['id'] in result['items']:continue
        original=checked.get(fact_key(p))
        if original:
            p['_check_fingerprint']=digest(json.dumps({'fact':fact_key(p),'version':VERSION,'as_of':as_of,'prompt':prompt,'model':config['model']},sort_keys=True).encode())
            bound={k:v for k,v in result['items'][original['id']].items() if k not in ('id','point_id','fingerprint','checked_at','report_value','report_unit','report_period')}
            save_result(output,p,{**bound,'reused_from_point':original['id']},result)
    result.update(finished_at=now(),elapsed_seconds=round(time.monotonic()-store.started,2),queries=store.queries,
                  documents=store.accesses,discovery_events=store.events)
    result['counts']={s:sum(v['status']==s for v in result['items'].values()) for s in sorted({v['status'] for v in result['items'].values()})}
    write_json(output/'runs/source-check-latest.json',result)
    return result


def save_result(output,point,bound,result):
    record={**bound,'point_id':point['id'],'fingerprint':point['_check_fingerprint'],'checked_at':now(),
            'report_value':point['value'],'report_unit':point['unit'],'report_period':point['period']}
    record['id']='PM-'+digest(json.dumps(record,sort_keys=True).encode())[:16]
    write_json(output/f"20-extraction/source-matches/{record['id']}.json",record)
    # A failed lookup does not erase original evidence already bound to this fact.
    old=point.get('source_check',{});attempt_id=record['id']
    if record['status'] in ('insufficient','unavailable') and not record.get('invalidate_saved_match'):
        candidates=[old]
        candidates.extend(read_json(output/f'20-extraction/source-matches/{mid}.json')
                          for mid in reversed(point.get('source_check_match_ids',[]))
                          if (output/f'20-extraction/source-matches/{mid}.json').is_file())
        for saved in candidates:
            if (saved.get('status') in ('matched','source_located','precision_limited','basis_differs','difference')
                and (saved.get('quote') or saved.get('evidence_inputs'))
                and all(saved.get(k)==record.get(k) for k in ('point_id','report_value','report_unit','report_period'))):
                record={**saved,'last_attempt_id':attempt_id}
                if record.get('metadata_notes') and record.get('derivation',{}).get('operation')=='cumulative_difference':
                    record['derivation']={'operation':'cumulative_difference','status':'unavailable'}
                    record.pop('calculation',None);record['status']='source_located'
                break
    point.pop('_check_fingerprint',None);point['source_check']=record
    # Reading/source checks do not silently satisfy the older chart approval contract.
    point['provenance_match_ids']=[mid for mid in point.get('provenance_match_ids',[]) if not (output/f'20-extraction/source-matches/{mid}.json').exists()]
    point.setdefault('source_check_match_ids',[]).append(attempt_id)
    if record['status']=='matched':point['provenance_status']='candidate_original' if record.get('source_kind')=='secondary_media' else 'verified_original'
    elif old.get('status')=='matched':point['provenance_status']='candidate_original'
    write_json(output/f"20-extraction/data-points/{point['id']}.json",point)
    result['items'][point['id']]=record


def source_summary(point):
    record=point.get('source_check') or {}
    status=record.get('status')
    if status=='author_estimate' or point.get('content_type') in ('forecast','report_author_estimate'):
        return '作者预测，出处为原研报。'
    if status:
        if status=='matched' and record.get('source_kind')=='secondary_media':return '与转述资料一致，原始发布尚未核对。'
        if status=='matched' and record.get('derivation'):return '由原始披露计算，与研报数值一致。'
        return {'source_located':'来源原文已保留。','matched':'与原始来源一致。','precision_limited':('已找到原始披露，图像估读请对照原值。' if point.get('value_quality')=='approximate_from_image' else '原始来源精度不足，暂不能精确核对。'),
                'basis_differs':'按注明口径计算可复现，与公告主口径不同。',
                'difference':'与原始来源数值有差异。','needs_clarification':'来源口径尚未对应。',
                'insufficient':'未找到支持该数据的原始来源。','unavailable':'本次来源核对未完成。'}.get(status,'未找到原始来源。')
    provenance=point.get('provenance_status','not_searched')
    if provenance=='inaccessible':return '原始来源暂时无法访问。'
    if provenance=='conflict':return '来源存在差异。'
    if provenance=='candidate_original':return '找到来源候选，尚未核实。'
    if point.get('provenance_attempt_ids') or provenance=='report_only':return '未找到原始来源。'
    return '暂未检索原始来源。'


def source_markdown(output,point):
    """Only bound supporting matches get direct evidence links, never unrelated search hits."""
    record=point.get('source_check')
    from .data_page import source_section
    from .claim_evidence import calculation_error_reason, calculation_basis_reason, calculation_support_reason
    reason=calculation_error_reason(output,point) or calculation_basis_reason(output,point) or calculation_support_reason(output,point)
    body=source_section(reason if reason else source_summary(point))
    if reason and (not record or not (record.get('quote') or record.get('evidence_inputs'))):return body
    if not record or record.get('status')=='author_estimate' or point.get('content_type') in ('forecast','report_author_estimate'):return body
    if record.get('metadata_notes'):body+='说明：'+'；'.join(record['metadata_notes'])+'。\n\n'
    if record.get('derivation'):
        formulas={'ratio_pct':'分子 ÷ 分母 × 100%','growth_pct':'（本期 ÷ 基期 − 1）× 100%',
                  'gross_margin_pct':'（营业收入 − 营业成本）÷ 营业收入 × 100%','eps_latest_shares':'归母净利润 ÷ 最新总股本',
                  'leverage_pct':'负债合计 ÷ 资产总计 × 100%','ownership_sum':'直接持股比例 + 间接持股比例',
                  'cumulative_difference':'本期年初累计金额 − 上一季度末年初累计金额 = 本季度单季金额'}
        if record['derivation'].get('value') is not None:
            value=Decimal(record['derivation']['value'])
            places=record.get('calculation',{}).get('report_decimals',2)
            if record['derivation']['operation']=='cumulative_difference':
                _,scale=unit_key(point['unit']);value=value/scale
                shown=format(value.normalize(),'f');unit=point['unit']
            else:
                shown=format(value.quantize(Decimal(1).scaleb(-places),rounding=ROUND_HALF_UP),'f');unit='%' if record['derivation']['unit']=='percent' else record['derivation']['unit']
            body+='计算：'+formulas[record['derivation']['operation']]+'。\n\n复算结果：'+shown+' '+unit+'。\n\n'
        else:body+='累计输入的期间或单位尚未对应，暂不能复算单季值。\n\n'
        for entry in record['evidence_inputs']:
            doc=read_json(output/f"20-extraction/sources/{entry['source_id']}.json")
            url=doc['url']+('#page='+str(entry['page']) if entry.get('page') else '')
            body+='['+doc['publisher']+' · '+entry.get('period','')+' · '+entry.get('input_metric',entry['metric_key'])+']('+url+')\n\n输入数值：'+entry['source_value']+' '+entry['source_unit']+'。\n\n> '+entry['quote'].replace('\n','\n> ')+'\n\n'
        return body
    if record.get('source_id') and not record.get('quote'):
        doc=read_json(output/f"20-extraction/sources/{record['source_id']}.json")
        chunk=next((c for c in doc['chunks'] if c['id']==record.get('chunk_id')),{})
        page=chunk.get('page')
        url=doc['url']+('#page='+str(page) if page and '#' not in doc['url'] else '')
        body+='[候选材料：'+doc['publisher']+'（口径未对应）]('+url.replace(')','%29')+')\n\n'
    if record.get('quote') and record.get('source_id'):
        doc=read_json(output/f"20-extraction/sources/{record['source_id']}.json")
        url=doc['url']+('#page='+str(record['page']) if record.get('page') and '#' not in doc['url'] else '')
        label=doc['publisher']+' · 原始发布材料'+(' · PDF第'+str(record['page'])+'页' if record.get('page') else '')
        body+='['+label+']('+url.replace(')','%29')+')\n\n'
        body+='原文列示：'+record['source_value']+' '+record['source_unit']+'。\n\n' if record['status']=='source_located' else '原文数值：'+record['source_value']+' '+record['source_unit']+'；研报数值：'+str(record['report_value'])+' '+record['report_unit']+'。\n\n'
        body+='对应原文：\n\n> '+record['quote'].replace('\n','\n> ')+'\n\n'
        if record['status']!='source_located' and record.get('calculation') and record['calculation']['source_scale']!=record['calculation']['report_scale']:
            body+='换算结果：'+record['calculation']['converted_value']+' '+record['report_unit']+'。\n\n'
    return body
