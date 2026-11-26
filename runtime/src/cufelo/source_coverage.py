"""Evidence coverage with explicit denominators, independent of model prose."""
from collections import Counter
from .storage import read_json, write_json, write_text


def write_coverage(output,vault):
    from .source_check import fact_key, source_summary, metric_key, period_key, unit_key, required_facets, compare_values
    points=[read_json(p) for p in (output/'20-extraction/data-points').glob('D*.json')]
    points=[p for p in points if p.get('record_status')=='active']
    actuals=[p for p in points if p.get('content_type')=='actual']
    facts={}
    for p in actuals:
        key=fact_key(p)
        if key not in facts or p.get('source_check',{}).get('status')=='matched':facts[key]=p
    counts=Counter(p.get('source_check',{}).get('status','not_scheduled') for p in facts.values())
    checked=sum(n for status,n in counts.items() if status!='not_scheduled')
    groups={};differences=[]
    for p in points:
        if p.get('value_quality')!='exact':continue
        kind,_=unit_key(p['unit']);metric=metric_key(p['metric'])
        key=(p['subject'],metric if metric!='other' else p['metric'],period_key(p['period']),kind,
             p.get('content_type'),tuple(sorted(required_facets(p).items())))
        if not kind or not key[2]:continue
        groups.setdefault(key,[]).append(p)
    for group in groups.values():
        first=group[0]
        others=[p for p in group[1:] if compare_values(first,str(p['value']),p['unit'])['status']=='difference']
        if others:differences.append({'point_ids':[first['id']]+[p['id'] for p in others],
                                     'status':'possible_internal_difference','note':'同指标多处数值不同，需区分口径；不据此认定研报错误。'})
    summary={'active_occurrences':len(points),'actual_occurrences':len(actuals),'distinct_actual_facts':len(facts),
             'processed_facts':checked,'status_counts':dict(counts),
             'internal_differences':differences,
             'original_matched_facts':sum(p.get('source_check',{}).get('status')=='matched' and p['source_check'].get('source_kind')!='secondary_media' for p in facts.values()),
             'independent_source_groups':len({p['source_check'].get('independence_group',p['source_check'].get('source_id')) for p in facts.values() if p.get('source_check',{}).get('source_id')})}
    write_json(vault/'_meta/source-coverage.json',summary)
    body=f"# 核查范围\n\n提取到{len(actuals)}处实际数据，合并为{len(facts)}项不同事实；其中{checked}项已有来源处理记录，{summary['original_matched_facts']}项与原始披露一致。\n\n预测与作者测算不计入上述实际数据分母；未找到、暂未完成和未安排分别保留。\n\n"
    body+='\n'.join('- [[数据/'+p['id']+'|'+p['metric']+' · '+p['period']+']]：'+source_summary(p) for p in facts.values())+'\n'
    if differences:
        body+='\n## 研报内部对照\n\n同指标存在不同数值，可能涉及口径差异；两处原值均保留。\n\n'
        by_id={p['id']:p for p in points}
        for row in differences:
            body+='- '+' · '.join('[[数据/'+pid+'|'+str(by_id[pid]['value'])+' '+by_id[pid]['unit']+']]' for pid in row['point_ids'])+'\n'
    write_text(vault/'来源/核查范围.md',body)
