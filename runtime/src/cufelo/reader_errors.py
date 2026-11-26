"""Surface program-confirmed numeric differences without rewriting report content."""
MARK='〔数值有误〕'


def collect_errors(points,calculations):
    from .source_check import fact_key
    errors=[];groups={};annotations={}
    for pid,p in points.items():
        record=p.get('source_check',{})
        if p.get('record_status')!='active' or p.get('value_quality')!='exact':continue
        if p.get('content_type')!='actual' or record.get('status')!='difference':continue
        if record.get('source_kind')=='secondary_media':continue
        if not record.get('quote') and not record.get('evidence_inputs'):continue
        key=fact_key(p)
        if key not in groups:
            entry={'kind':'source_difference','point_ids':[],'metric':p['metric'],'period':p['period'],
                   'subject':p['subject'],'source_value':record.get('source_value'),
                   'source_unit':record.get('source_unit'),'calculation':record.get('calculation'),
                   'derivation':record.get('derivation')}
            groups[key]=entry;errors.append(entry)
        groups[key]['point_ids'].append(pid);annotations[pid]=MARK
    seen=set()
    for record in calculations:
        pid=record.get('result_id')
        if record.get('status')!='difference' or pid not in points or pid in seen:continue
        if not record.get('input_ids') or 'computed_value' not in record:continue
        if points[pid].get('record_status')!='active':continue
        seen.add(pid);annotations[pid]=MARK
        key=fact_key(points[pid])
        if key in groups:
            if pid not in groups[key]['point_ids']:groups[key]['point_ids'].append(pid)
            groups[key]['calculation_evidence']=record
            continue
        entry={'kind':'calculation_difference','point_ids':[pid],'metric':points[pid]['metric'],
                       'subject':points[pid]['subject'],'period':points[pid]['period'],
                       'computed_value':record['computed_value'],'formula':record.get('formula'),
                       'unit':points[pid]['unit']}
        groups[key]=entry;errors.append(entry)
    for pid,p in points.items():
        if p.get('record_status')=='active' and p.get('value_quality')=='exact' and fact_key(p) in groups:
            annotations[pid]=MARK
            if pid not in groups[fact_key(p)]['point_ids']:groups[fact_key(p)]['point_ids'].append(pid)
    return errors,annotations


def error_summary(errors,points):
    from .claim_evidence import number_label
    from decimal import Decimal, ROUND_HALF_UP
    def display(value):
        return format(Decimal(str(value)).quantize(Decimal('0.01'),rounding=ROUND_HALF_UP),'f').rstrip('0').rstrip('.')
    body='\n## 错误汇总\n\n'
    if not errors:return body+'暂未发现数值错误。\n'
    body+='以下数字保留研报原值，正文引用处已标注“数值有误”；点击查看证据与计算依据。\n\n'
    for row in errors:
        pid=row['point_ids'][0];point=points[pid]
        body+='- '+row['subject']+' · '+row['metric']+' · '+row['period']+'：研报原值[[数据/'+pid+'|'+number_label(point)+MARK+']]；'
        if row['kind']=='calculation_difference':body+='按列示输入计算为'+display(row['computed_value'])+' '+row['unit']+'。'
        elif (row.get('calculation') or {}).get('converted_value') is not None:
            label='由原始披露计算为' if row.get('derivation') else '原始披露折合'
            body+=label+display(row['calculation']['converted_value'])+' '+point['unit']+'。'
        elif row.get('source_value') is not None:body+='原始披露为'+str(row['source_value'])+' '+str(row.get('source_unit',''))+'。'
        else:body+='由原始披露计算，与研报值不一致。'
        body+='\n'
    return body
