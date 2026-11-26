"""Turn model-selected evidence IDs into links and reproducible arithmetic."""
import re
from decimal import Decimal, ROUND_HALF_UP

from .source_check import unit_key, metric_key, period_key, required_facets
from .storage import read_json, write_json

TOKEN = re.compile(r'\{\{(D\d+)\}\}')
MEASUREMENT = re.compile(r'(?:US\$|HK\$|NT\$|USD|HKD|RMB|CNY|\$)\s*\d[\d,.]*|\d+(?:\.\d+)?\s*(?:[%％]|[xX倍]|[百千万亿]*(?:美元|港元|人民币|新台币|新臺幣|元)|billion|million)')


def numeric_span_matches(point,literal):
    numbers=[Decimal(n.replace(',','')) for n in re.findall(r'-?\d+(?:,\d{3})*(?:\.\d+)?',literal)]
    pk,ps=unit_key(point['unit']);lk,ls=unit_key(literal)
    value=Decimal(str(point['value']))
    if pk and lk:return pk==lk and any(n*ls==value*ps for n in numbers)
    return value in numbers


def number_label(point):
    value=format(Decimal(str(point['value'])), 'f')
    if '.' in value:value=value.rstrip('0').rstrip('.')
    prefix='约' if point.get('value_quality')=='approximate_from_image' else ''
    return prefix+value+('' if point['unit']=='%' else ' ')+point['unit']


def data_link(pid,point,label=None,annotations=None):
    return '[[数据/'+pid+'|'+(label if label is not None else number_label(point))+(annotations or {}).get(pid,'')+']]'


def linked_prose(prose, points, unbound_target=None, annotations=None):
    if unbound_target:
        prose=MEASUREMENT.sub(lambda m:'[['+(unbound_target(m[0]) if callable(unbound_target) else unbound_target)+'|'+m[0]+']]',prose)
    # Model prose can leave the unit after a data token. The generated label
    # already contains it; consume only the exact matching unit, once.
    pattern=re.compile(r'\{\{(D\d+)\}\}(?P<tail>[^{}]*)')
    def replace(match):
        point=points[match[1]];tail=match['tail'];unit=point.get('unit','')
        if unit:
            suffix=re.match(r'\s*'+r'\s*'.join(re.escape(c) for c in unit),tail)
            if suffix:tail=tail[suffix.end():]
        return data_link(match[1],point,annotations=annotations)+tail
    return pattern.sub(replace,prose)


def calculate(spec, points):
    """Named operations only; model formulas are never executed."""
    inputs=[points[pid] for pid in spec['input_ids']]
    if spec['result_id'] in spec['input_ids']:raise ValueError('计算结果不能作为自身输入')
    if spec['operation']=='sum' and len(inputs)>=2:a,b=inputs[:2]
    else:a,b=inputs
    target=points[spec['result_id']]
    if spec['operation']=='growth_pct':
        current_period=period_key(target['period'])
        if current_period==period_key(b['period']) and current_period!=period_key(a['period']):
            spec={**spec,'original_input_ids':list(spec['input_ids']),'input_ids':list(reversed(spec['input_ids']))}
            a,b=b,a
            inputs=[a,b]
        if not current_period or current_period!=period_key(a['period']):raise ValueError('增长率结果期间与本期输入不对应')
        result_metric=metric_key(target['metric'])
        if result_metric!='other' and result_metric!=metric_key(a['metric']):raise ValueError('增长率结果与输入指标不对应')
    if a['subject']!=b['subject'] or target['subject']!=a['subject']:
        raise ValueError('计算输入主体不同')
    ak,ascale=unit_key(a['unit']);bk,bscale=unit_key(b['unit'])
    if ak is None or ak!=bk:raise ValueError('计算输入币种或单位不一致')
    if a['content_type']!=b['content_type'] and spec['operation']!='growth_pct':raise ValueError('实际与预测口径不能混算')
    if required_facets(a)!=required_facets(b):raise ValueError('计算输入会计口径不一致')
    x=Decimal(str(a['value']))*ascale;y=Decimal(str(b['value']))*bscale
    operation=spec['operation'];tk,tscale=unit_key(target['unit'])
    if operation=='growth_pct':
        if metric_key(a['metric'])!=metric_key(b['metric']) or metric_key(a['metric'])=='other':
            raise ValueError('增长率须使用同一个可识别指标')
        if period_key(a['period'])==period_key(b['period']):raise ValueError('增长率缺少不同期间的基期')
        if y==0:raise ValueError('比较基期为零')
        if tk!='percent':raise ValueError('增长率结果须为百分比')
        value=(x/y-1)*100;formula='(本期 / 基期 - 1) × 100%'
    elif operation=='gross_margin_pct':
        if period_key(a['period'])!=period_key(b['period']):raise ValueError('毛利率输入期间不一致')
        if metric_key(a['metric']) not in ('revenue','total_operating_revenue') or metric_key(b['metric'])!='cost':raise ValueError('毛利率须引用收入和成本')
        if x==0:raise ValueError('收入为零')
        if tk!='percent':raise ValueError('毛利率结果须为百分比')
        value=(x-y)/x*100;formula='（营业收入 − 营业成本）÷ 营业收入 × 100%'
    elif operation=='sum':
        if period_key(a['period'])!=period_key(b['period']):raise ValueError('合计输入期间不一致')
        if tk!=ak:raise ValueError('合计结果单位不一致')
        if any(p['subject']!=a['subject'] or unit_key(p['unit'])[0]!=ak or period_key(p['period'])!=period_key(a['period']) for p in inputs):raise ValueError('合计输入口径不一致')
        value=sum(Decimal(str(p['value']))*unit_key(p['unit'])[1] for p in inputs)/tscale;formula='各项相加（统一单位）'
    elif operation in ('ratio_pct','ratio'):
        if a['period']!=b['period']:raise ValueError('占比输入期间不一致')
        if y==0:raise ValueError('分母为零')
        operation='ratio' if tk=='multiple' else operation
        if tk not in ('percent','multiple'):raise ValueError('比值结果须为百分比或倍数')
        value=x/y*(100 if operation=='ratio_pct' else 1)
        formula='分子 / 分母 × 100%' if operation=='ratio_pct' else '分子 / 分母'
    elif operation=='difference':
        if tk!=ak:raise ValueError('差额结果单位不一致')
        value=(x-y)/tscale;formula='第一项 − 第二项（统一单位）'
    else:raise ValueError('不支持的计算类型')
    literal=next((n.replace(',','') for n in re.findall(r'-?\d+(?:,\d{3})*(?:\.\d+)?',target.get('quote','')) if Decimal(n.replace(',',''))==Decimal(str(target['value']))),str(target['value']))
    places=len(literal.split('.')[1]) if '.' in literal else 0
    rounded=value.quantize(Decimal(1).scaleb(-places),rounding=ROUND_HALF_UP)
    from .verification_math import Interval,operation as interval_operation
    ranges=[]
    for p in inputs:
        token=next((n.replace(',','') for n in re.findall(r'-?\d+(?:,\d{3})*(?:\.\d+)?',p.get('quote','')) if Decimal(n.replace(',',''))==Decimal(str(p['value']))),str(p['value']))
        digits=len(token.split('.')[1]) if '.' in token else 0
        scale=unit_key(p['unit'])[1]
        ranges.append(Interval.printed(Decimal(str(p['value']))*scale,Decimal(1).scaleb(-digits)*scale))
    if operation in ('growth_pct','ratio_pct','ratio','gross_margin_pct'):span=interval_operation(operation,ranges)
    else:
        span=ranges[0]
        for r in ranges[1:]:span=span+r if operation=='sum' else span-r
        span=Interval(span.low/tscale,span.high/tscale)
    target_span=Interval.printed(Decimal(str(target['value'])),Decimal(1).scaleb(-places))
    status='matched' if rounded==Decimal(str(target['value'])) else 'precision_limited' if span.overlaps(target_span) else 'difference'
    basis={}
    if status=='difference' and operation=='gross_margin_pct':
        for pid,tax in points.items():
            if not re.fullmatch(r'(?:主营业务)?税金及附加',tax['metric']):continue
            if tax['subject']!=a['subject'] or period_key(tax['period'])!=period_key(a['period']):continue
            if tax.get('source_anchors')!=a.get('source_anchors'):continue
            kind,scale=unit_key(tax['unit'])
            if kind!=ak or tax['content_type']!=a['content_type']:continue
            t=Decimal(str(tax['value']))*scale
            alternate=(x-y-t)/x*100
            if alternate.quantize(Decimal(1).scaleb(-places),rounding=ROUND_HALF_UP)==Decimal(str(target['value'])):
                status='basis_differs'
                basis={'basis_input_ids':[pid],'basis_value':str(alternate),
                       'basis_note':'按扣除税金及附加后的利润率可复现研报值，与通常毛利率定义不同。'}
                break
    return dict(spec,operation=operation,status=status,computed_interval=span.values(),**basis,
                computed_value=str(value),rounded_value=str(rounded),formula=formula,
                note='按研报列示输入与结果披露精度核算；输入的外部出处核对另列。')


def save_calculations(output, claims, points):
    records=[]
    audit=output/'20-extraction/audit-report.json'
    if audit.exists():records.extend(read_json(audit).get('calculations',[]))
    for index,claim in enumerate(claims):
        for spec in claim.get('calculations',[]):
            try:record=calculate(spec,points)
            except (ValueError,KeyError,ArithmeticError,TypeError) as exc:
                record=dict(spec,status='insufficient',note=str(exc))
            records.append(dict(record,claim_index=index))
    # Recover omitted annual growth relations only when the input identity is unique.
    known={r.get('result_id') for r in records if r.get('status')!='insufficient'}
    for pid,target in points.items():
        if pid in known or not re.search(r'同比|增速|增长率',target.get('metric','')):continue
        year=period_key(target.get('period',''))
        if not year or not re.fullmatch(r'\d{4}',year):continue
        base=re.sub(r'同比增长率|同比增速|同比增长|增长率|增速|同比','',target['metric'])
        metric=metric_key(base)
        if metric=='other':continue
        chosen=[]
        for period in (year,str(int(year)-1)):
            pool=[p for p in points.values() if p.get('subject')==target.get('subject') and period_key(p.get('period',''))==period and metric_key(p.get('metric',''))==metric
                  and not re.search(r'同比|增长|增速',p.get('metric','')) and p.get('source_anchors') and p.get('content_type')==target.get('content_type') and p.get('value_quality')!='approximate_from_image']
            same=[p for p in pool if set(p['source_anchors']) & set(target.get('source_anchors',[]))]
            if same:pool=same
            identities={(unit_key(p['unit'])[0],Decimal(str(p['value']))*unit_key(p['unit'])[1]) for p in pool if unit_key(p['unit'])[0]}
            if len(identities)!=1:break
            chosen.append(pool[0]['id'])
        if len(chosen)==2:
            spec={'operation':'growth_pct','input_ids':chosen,'result_id':pid}
            try:records.append(dict(calculate(spec,points),relation_origin='unique_annual_inputs'))
            except (ValueError,KeyError,ArithmeticError,TypeError):pass
    write_json(output/'20-extraction/calculation-checks.json',records)
    return records


def calculation_error_reason(output, point):
    """Put confirmed arithmetic errors where the reader first looks for support."""
    path=output/'20-extraction/calculation-checks.json'
    if not path.exists():return ''
    rows=[r for r in read_json(path) if r.get('result_id')==point['id'] and r.get('status')=='difference']
    body=''
    for record in rows:
        value=format(Decimal(record['computed_value']).quantize(Decimal('0.01'),rounding=ROUND_HALF_UP),'f').rstrip('0').rstrip('.')
        inputs=[]
        for pid in record['input_ids']:
            p=read_json(output/f'20-extraction/data-points/{pid}.json')
            inputs.append('[[数据/'+pid+'|'+p['metric']+' '+number_label(p)+']]')
        body+='计算有误：研报列示'+number_label(point)+'，按研报列示输入计算应为'+value+' '+point['unit']+'。\n\n'
        body+='计算方法：'+record['formula']+'。\n\n输入：'+'；'.join(inputs)+'。\n\n'
    return body


def calculation_markdown(output, pid):
    path=output/'20-extraction/calculation-checks.json'
    if not path.exists():return ''
    body=''
    for record in read_json(path):
        if record.get('result_id')!=pid:continue
        body+='## 计算核对\n\n'
        body+= {'matched':'按列示输入计算，与研报结果一致。','basis_differs':record.get('basis_note','计算口径不同。'),'precision_limited':'考虑输入舍入精度，研报值落在可计算范围内。','difference':'按列示输入计算，与研报结果存在差异。','insufficient':'现有输入不足以完成计算核对。'}[record['status']]+'\n\n'
        if record['status']=='basis_differs':
            body+='税金输入：'+' · '.join('[[数据/'+p+'|税金及附加]]' for p in record['basis_input_ids'])+'。\n\n'
        if 'formula' in record:
            body+=record['formula']+'；计算结果：'+record['rounded_value']+'。\n\n'
        body+='输入：'+' · '.join('[[数据/'+p+'|查看输入 '+p+']]' for p in record.get('input_ids',[]))+'\n\n'+record['note']+'\n\n'
    return body


def calculation_basis_reason(output, point):
    path=output/'20-extraction/calculation-checks.json'
    if not path.exists():return ''
    for record in read_json(path):
        if record.get('result_id')!=point['id'] or record.get('status')!='basis_differs':continue
        ids=record['input_ids']+record.get('basis_input_ids',[])
        links=[]
        for pid in ids:
            p=read_json(output/f'20-extraction/data-points/{pid}.json')
            links.append('[[数据/'+pid+'|'+p['metric']+' '+number_label(p)+']]')
        return '口径不同：扣除税金及附加后，可复现研报列示的'+number_label(point)+'。\n\n计算方法：（营业收入 − 营业成本 − 税金及附加）÷ 营业收入 × 100%。\n\n输入：'+'；'.join(links)+'。\n\n'
    return ''


def calculation_support_reason(output, point):
    """Successful and rounding-compatible calculations also have a visible source."""
    path=output/'20-extraction/calculation-checks.json'
    if not path.exists():return ''
    for record in read_json(path):
        if record.get('result_id')!=point['id'] or record.get('status') not in ('matched','precision_limited'):continue
        inputs=[]
        for pid in record.get('input_ids',[]):
            p=read_json(output/f'20-extraction/data-points/{pid}.json')
            inputs.append(data_link(pid,p,p['metric']+' · '+p.get('period','')+' · '+number_label(p)))
        note='与研报值一致。' if record['status']=='matched' else '考虑原始输入的四舍五入精度，与研报约数相容，不认定为错误。'
        return '依据原始数据计算：'+record['formula']+'。\n\n计算结果约为'+record['rounded_value']+' '+point['unit']+'；'+note+'\n\n输入：'+'；'.join(inputs)+'。\n\n输入的原始证据及外部来源见各输入项。\n\n'
    return ''
