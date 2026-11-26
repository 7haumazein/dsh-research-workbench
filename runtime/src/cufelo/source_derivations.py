"""Bind every formula input to original evidence; execute named operations only."""
from decimal import Decimal, ROUND_HALF_UP

from .verification_math import Interval, operation


FLOW_METRICS={'revenue','total_operating_revenue','net_income','net_income_parent','gross_profit','operating_income','operating_cash_flow','capex','cost','research_expense'}


def quarter_flow(point):
    import re
    from .source_check import metric_key,period_key,unit_key
    return (metric_key(point.get('metric')) in FLOW_METRICS
            and bool(re.fullmatch(r'20\d{2}-Q[234]',period_key(point.get('period')) or ''))
            and unit_key(point.get('unit'))[0] in ('CNY','USD','HKD','TWD'))


def bind_derivation(point,item,chunks,documents):
    from .source_check import bind_item, metric_key, period_key, decimal, unit_key, compare_values
    spec=item['derivation'];name=spec['operation'];inputs=spec['inputs']
    expected=metric_key(point['metric'])
    if name=='cumulative_difference':
        import re
        target_period=period_key(point['period']) or ''
        quarter=re.fullmatch(r'(20\d{2})-Q([234])',target_period)
        if not quarter or len(inputs)!=2:raise ValueError('单季差额需要明确季度及两个累计输入')
        year,q=quarter[1],int(quarter[2])
        wanted=(year if q==4 else year+'-YTD-Q'+str(q),year+'-Q1' if q==2 else year+'-YTD-Q'+str(q-1))
        if tuple(period_key(x.get('period')) for x in inputs)!=wanted:raise ValueError('累计差额输入期间不对应目标单季')
        if expected not in FLOW_METRICS or any(metric_key(x.get('metric'))!=expected for x in inputs):raise ValueError('累计差额输入必须为同一流量指标')
        kinds=[unit_key(x.get('unit'))[0] for x in inputs]
        if kinds[0]!=kinds[1] or kinds[0] not in ('CNY','USD','HKD','TWD'):raise ValueError('累计差额输入必须为同币种金额')
        scopes={x.get('scope') for x in inputs if x.get('scope') not in (None,'','unknown')}
        if len(scopes)>1:raise ValueError('累计差额输入合并口径不同')
    roles={'gross_margin_pct':('revenue','cost'),'eps_latest_shares':('net_income_parent','shares'),
           'ratio_pct':('research_expense','revenue'),'leverage_pct':('liabilities','assets'),'ownership_sum':('ownership','ownership')}
    target={'gross_margin_pct':'gross_margin','eps_latest_shares':'eps','ratio_pct':'research_ratio','leverage_pct':'leverage','ownership_sum':'ownership'}
    if name=='ratio_pct' and expected=='net_margin':
        roles[name]=('net_income','revenue');target[name]='net_margin'
    input_notes=[]
    if name not in ('growth_pct','cumulative_difference') and target.get(name)!=expected:input_notes.append('计算目标指标尚未对应')
    if len(inputs)!=2:raise ValueError('Calculation requires two evidenced inputs')
    keys=tuple(metric_key(i.get('metric')) for i in inputs)
    if name=='growth_pct':
        if not any(w in point['metric'].lower() for w in ('增长','增速','growth','yoy','qoq')) or keys[0]!=keys[1] or keys[0]=='other':
            input_notes.append('增长计算的输入指标尚未对应')
    elif name!='cumulative_difference' and keys!=roles[name]:input_notes.append('计算输入指标尚未对应')
    records=[];values=[];intervals=[]
    for source in inputs:
        value=decimal(source['value_text'])
        synthetic={**point,'metric':source.get('metric') or point['metric'],'unit':source.get('unit'),'value':float(value),
                   'quote':source['quote'],'period':source.get('period') or '', 'value_quality':'exact'}
        if name=='ownership_sum':synthetic['metric']=point['metric']+' · '+(source.get('metric') or '')
        record=bind_item(synthetic,source,chunks,documents)
        record['input_metric']=source.get('metric') or point['metric']
        if record['status'] not in ('matched','source_located','precision_limited'):raise ValueError('Calculation input lacks matching original evidence')
        if name not in ('eps_latest_shares','growth_pct','cumulative_difference') and period_key(point['period'])!=source.get('period') and not (name=='ownership_sum' and period_key(point['period']) is None):
            record.setdefault('metadata_notes',[]).append('计算输入期间未对应')
        records.append(record)
        _,scale=unit_key(source.get('unit'))
        if scale is None:
            return {'status':'source_located','source_id':record['source_id'],'chunk_id':record['chunk_id'],
                    'quote':record.get('quote'),'source_value':source['value_text'],'source_unit':source.get('unit') or '未明确',
                    'page':record.get('page'),'metadata_notes':['输入单位未明确，保留原始数值'],'reason':'已找到原文依据'}
        values.append(value*scale)
        step=Decimal(1).scaleb(value.as_tuple().exponent)*scale
        intervals.append(Interval.printed(value*scale,step))
    if name=='growth_pct' and inputs[0].get('period')==inputs[1].get('period'):input_notes.append('增长计算的基期未明确')
    unresolved=list(dict.fromkeys(input_notes+[n for r in records for n in r.get('metadata_notes',[])]))
    if unresolved and name=='cumulative_difference':
        return {'status':'source_located','reason':'已定位累计输入，口径尚未对应，暂不能复算单季值',
                'metadata_notes':unresolved,'derivation':{'operation':name,'status':'unavailable'},
                'evidence_inputs':records,'source_id':records[0]['source_id'],'chunk_id':records[0]['chunk_id']}
    result=operation(name,values);span=operation(name,intervals)
    result_unit='CNY_per_share' if name=='eps_latest_shares' else 'percent'
    if name=='cumulative_difference':result_unit=unit_key(inputs[0]['unit'])[0]
    if name=='eps_latest_shares':
        kind,_=unit_key(inputs[0]['unit']);result_unit=kind+'_per_share'
    comparison=compare_values(point,str(result),result_unit)
    _,scale=unit_key(point['unit'])
    if scale is None:
        scale=Decimal(1);input_notes.append('研报单位未明确')
    if expected=='eps':scale=Decimal(1)
    low,high=span.low/scale,span.high/scale
    places=comparison.get('calculation',{}).get('report_decimals',2)
    report_span=Interval.printed(decimal(point['value']),Decimal(1).scaleb(-places))
    if comparison['status']=='difference' and Interval(low,high).overlaps(report_span):comparison['status']='precision_limited'
    basis_differs=name=='eps_latest_shares' and comparison['status']=='matched'
    notes=list(dict.fromkeys(input_notes+[n for r in records for n in r.get('metadata_notes',[])]))
    if notes:comparison.update(numeric_status=comparison['status'],status='source_located',metadata_notes=notes,match_scope='numeric_only')
    return {**comparison,'status':'source_located' if notes else 'basis_differs' if basis_differs else comparison['status'],
            'reason':'计算输入原文已保留' if notes else '按最新股本摊薄后可复现研报值，与基本/稀释EPS口径不同' if basis_differs else '由原始披露输入计算',
            'derivation':{'operation':name,'value':str(result),'interval':[str(low),str(high)],'unit':result_unit},
            'evidence_inputs':records,'source_id':records[0]['source_id'],'chunk_id':records[0]['chunk_id'],
            'source_kind':'secondary_media' if any(r.get('source_kind')=='secondary_media' for r in records) else records[0].get('source_kind','issuer_filing'),
            'independence_group':'+'.join(sorted({r.get('independence_group',r['source_id']) for r in records})),
            'source_published_at':records[0].get('source_published_at')}
