"""Whole-input audit: literal table inventory, Qwen prose facts, program arithmetic."""
import re
import json
from .storage import read_json, write_json, write_text, now, digest
from .source_check import decimal, period_key
from .progress import emit
from .financial_units import printed_unit, normalize_units


def complete_audit_items(response):
    """Keep fully returned JSON items when a long reply ends mid-item."""
    from .gateway import parse_content
    try:return parse_content(response)
    except ValueError:
        text=response['choices'][0]['message']['content'];result={};decoder=json.JSONDecoder()
        for key in ('facts','calculations'):
            marker=re.search(r'"'+key+r'"\s*:\s*\[',text);rows=[]
            if marker:
                pos=marker.end()
                while pos<len(text):
                    while pos<len(text) and text[pos] in ' \r\n\t,':pos+=1
                    if pos==len(text) or text[pos]==']':break
                    try:item,end=decoder.raw_decode(text,pos)
                    except ValueError:break
                    rows.append(item);pos=end
            result[key]=rows
        if not result['facts']:raise ValueError('No complete audit facts in reply')
        return result


def prepare_pages(output):
    raw=(output/'00-source/report.md').read_text(encoding='utf-8-sig')
    markers=list(re.finditer(r'<!--\s*PDF\s*第\s*(\d+)\s*页\s*-->',raw))
    if markers:
        starts=[(int(m[1]),0 if i==0 else m.start()) for i,m in enumerate(markers)]
    else:
        starts=[(i+1,m.start()) for i,m in enumerate(re.finditer(r'(?m)^#{1,3} ',raw))] or [(1,0)]
        starts[0]=(starts[0][0],0)
    pages=[]
    for i,(page,start) in enumerate(starts):
        end=starts[i+1][1] if i+1<len(starts) else len(raw)
        pages.append(dict(id=f'src-audit-p{page}-{i}',page=page,text=raw[start:end].strip(),start=start,end=end))
    existing=read_json(output/'10-normalized/block-index.json')
    existing=[b for b in existing if not b['id'].startswith('src-audit-')]
    write_json(output/'10-normalized/block-index.json',existing+pages)
    normalized='\n\n'.join(p['text']+'\n\n^'+p['id'] for p in pages)
    if not re.search(r'(?m)^\^src-import-tail\s*$',normalized):normalized+='\n\n^src-import-tail\n'
    write_text(output/'10-normalized/report-with-anchors.md',normalized)
    for path in (output/'20-extraction/cards').glob('F*.json'):
        card=read_json(path)
        if card.get('source_anchors')==['src-import-tail']:
            related=[p for p in pages if card['image_path'] in p['text']]
            if related:
                card['source_anchors']=[p['id'] for p in related];card['context']=related[0]['text']
                card['nearby_context']=raw[max(0,related[0]['start']-1200):related[0]['end']+1200]
                write_json(path,card)
    return pages


def table_inventory(output,pages):
    """Read numerical cells as printed; column years and row names define facts."""
    metadata=read_json(output/'00-source/import-manifest.json')['metadata']
    company=metadata.get('company',metadata.get('subject','未明确'))
    facts=[];relations=[];previous_headers=[];row_values={}
    for page in pages:
        for match in re.finditer(r'(?m)^\|.*\n\|\s*:?-+.*(?:\n\|.*)*',page['text']):
            lines=match[0].splitlines();rows=[[c.strip() for c in line.strip().strip('|').split('|')] for line in lines]
            header=rows[0];body=rows[2:]
            if any(period_key(c) for c in header[1:]):previous_headers=header
            elif previous_headers and len(header)==len(previous_headers) and any(re.fullmatch(r'-?[\d,.]+%?',c) for c in header[1:] if c):
                body=[header]+body;header=previous_headers
            else:continue
            # PDF template tags can be interleaved with Chinese labels (e.g. 百]万元).
            unit_header=re.sub(r'[A-Za-z_\[\]\s*]','',header[0])
            table_unit=next((unit for unit in ('百万元','亿元','万元','千元','元') if unit in unit_header),'未明确')
            if re.search(r'million',header[0],re.I):table_unit='百万元'
            parent_metric='';current_rows={};section=''
            for row,line in zip(body,lines[2:] if body==rows[2:] else [lines[0]]+lines[2:]):
                metric=row[0].strip()
                if not metric:continue
                if not any(re.search(r'\d',c) for c in row[1:]):section=metric;continue
                if (re.fullmatch(r'同比(?:增长)?(?:[（(][%％][）)])?',metric) or metric in ('增速','yoy')) and parent_metric:metric=parent_metric+'同比增长'
                elif re.search(r'成长|增长',section) and not re.search(r'率|增长|增速',metric):metric+='同比增长'
                elif not re.search(r'比率|费用率|毛利率|同比|变化',metric):parent_metric=metric
                for column,cell in enumerate(row[1:],1):
                    if column>=len(header):continue
                    period=period_key(header[column])
                    if not period or not re.fullmatch(r'[-−]?[\d,]+(?:\.\d+)?[%％]?',cell):continue
                    unit='%' if '%' in cell or '％' in cell or re.search(r'率|占比|同比|增速',metric) else ('倍' if metric.upper() in ('PE','PB') else '元/股' if '每股' in metric else table_unit)
                    explicit=re.search(r'[（(](百万元|亿元|万元|元)[）)]',metric)
                    if explicit and unit not in ('%','元/股'):unit=explicit[1]
                    unit=printed_unit(metric,cell,unit)
                    fact=dict(subject=company,metric=metric,period=period,unit=unit,value=float(decimal(cell)),
                              content_type='forecast' if re.search(r'E|预测',header[column],re.I) else 'actual',
                              source_anchor=page['id'],quote=line,table_id=None,cell=None)
                    index=len(facts);facts.append(fact)
                    key_metric=re.sub(r'[（(](?:百万元|亿元|万元|元)[）)]','',metric)
                    current_rows[(key_metric,period)]=index
                    row_values[(key_metric,period)]=index
                    if metric.endswith('同比增长'):
                        base=re.sub(r'[（(](?:百万元|亿元|万元|元)[）)]','',metric[:-4]);current=row_values.get((base,period))
                        previous=next((row_values.get((base,period_key(header[j]))) for j in range(column-1,0,-1) if row_values.get((base,period_key(header[j]))) is not None),None)
                        if current is not None and previous is not None:relations.append(dict(operation='growth_pct',input_indices=[current,previous],result_index=index))
            for (metric,period),target in current_rows.items():
                if metric=='毛利率':
                    revenue=row_values.get(('营业收入',period));cost=row_values.get(('营业成本',period))
                    if revenue is not None and cost is not None:relations.append(dict(operation='gross_margin_pct',input_indices=[revenue,cost],result_index=target))
    return facts,relations


def refresh_saved_audit(output):
    """Apply common table semantics and arithmetic fixes to saved evidence, without API calls."""
    from .claim_evidence import calculate
    normalize_units(output)
    pages=prepare_pages(output);facts,table_relations=table_inventory(output,pages)
    lookup={(f['subject'],period_key(f['period']),f['quote'],f['value']):f for f in facts}
    points={}
    for path in (output/'20-extraction/data-points').glob('D*.json'):
        p=read_json(path);f=lookup.get((p['subject'],period_key(p['period']),p['quote'],p['value']))
        if f and (p['metric']!=f['metric'] or p['unit']!=f['unit']):
            p['table_semantics_previous']={'metric':p['metric'],'unit':p['unit']}
            p.update(metric=f['metric'],unit=f['unit']);write_json(path,p)
        points[p['id']]=p
    path=output/'20-extraction/audit-report.json'
    audit=read_json(path)
    records=[];seen=set()
    by_fact={(p['subject'],period_key(p['period']),p['quote'],p['value']):pid for pid,p in points.items() if p.get('record_status')=='active'}
    table_specs=[]
    for relation in table_relations:
        def point_id(index):
            f=facts[index];return by_fact[(f['subject'],period_key(f['period']),f['quote'],f['value'])]
        try:table_specs.append({'operation':relation['operation'],'input_ids':[point_id(i) for i in relation['input_indices']],'result_id':point_id(relation['result_index'])})
        except KeyError:continue
    for saved in audit['calculations']+table_specs:
        spec={k:saved[k] for k in ('operation','input_ids','result_id')}
        signature=str(spec)
        if signature in seen:continue
        seen.add(signature)
        try:records.append(calculate(spec,points))
        except (ValueError,KeyError,ArithmeticError,TypeError) as exc:records.append(dict(spec,status='insufficient',note=str(exc)))
    audit['calculations']=records;write_json(path,audit)
    return audit


def audit_report(output,config):
    from .report_analysis import qwen_stage,materialize_report,validate_report
    from .claim_evidence import calculate
    emit('audit-report',phase='preparing',detail='定位全文页码并逐格读取原表')
    if (output/'20-extraction/audit-report.json').exists():refresh_saved_audit(output)
    normalize_units(output)
    pages=prepare_pages(output);facts,relations=table_inventory(output,pages)
    run={'id':'AT-'+digest(str(facts).encode())[:12],'candidate':{'facts':facts},'created_at':now()}
    run=materialize_report(output,run,current_name='audit-table-facts',append_only=True)
    table_ids=run['fact_data_point_ids'];all_ids=list(table_ids);checks=[];issues=[]
    for relation in relations:checks.append(dict(operation=relation['operation'],input_ids=[table_ids[j] for j in relation['input_indices']],result_id=table_ids[relation['result_index']]))
    batches=[];batch=[];size=0
    for page in pages:
        if batch and size+len(page['text'])>6500:batches.append(batch);batch=[];size=0
        batch.append(page);size+=len(page['text'])
    if batch:batches.append(batch)
    for i,batch in enumerate(batches):
        anchors={p['id'] for p in batch}
        table_points=[read_json(output/f'20-extraction/data-points/{pid}.json') for pid in table_ids]
        table_points=[p for p in table_points if p['source_anchor'] in anchors]
        data={'metadata':read_json(output/'00-source/import-manifest.json')['metadata'],
              'blocks':batch,'tables':[],'table_points':[{k:p[k] for k in ('id','metric','period','unit','value','source_anchor')} for p in table_points],
              '_progress':{'current':i+1,'total':len(batches)}}
        def normalize(value):
            if isinstance(value,list):value={'facts':value,'calculations':[]}
            if not isinstance(value,dict):raise ValueError('Audit reply must contain facts and calculations')
            accepted=[];records=[];mapping={}
            for j,f in enumerate(value.get('facts',[])):
                try:
                    f=dict(f,table_id=None,cell=None)
                    harness=dict(overview='',claims=[],facts=[f],financial_checks=[],research_methods=[],chart_requests=[],unresolved=[])
                    validate_report(harness,{**data,'figures':[]},set());mapping[j]=len(accepted);accepted.append(f)
                except (ValueError,KeyError,TypeError) as exc:records.append({'kind':'audit_fact','error':str(exc)})
            local_ids={f.get('local_id'):'fact:'+str(j) for j,f in enumerate(accepted) if f.get('local_id')}
            calculations=[]
            for c in value.get('calculations',[]):
                def ref(r):
                    if not isinstance(r,str):raise ValueError('Calculation reference is not a fact ID')
                    if r in local_ids:return local_ids[r]
                    return 'fact:'+str(mapping[int(r[5:])]) if r.startswith('fact:') else r
                try:
                    c=dict(c);c['input_refs']=[ref(r) for r in c['input_refs']]
                    c['result_ref']=ref(c['result_ref']);calculations.append(c)
                except (ValueError,KeyError,TypeError) as exc:
                    records.append({'kind':'audit_calculation','error':str(exc)})
            return {'facts':accepted,'calculations':calculations},records
        try:
            cached=output/f'20-extraction/audit-part-{i+1:03}.json'
            if cached.exists():
                saved=read_json(cached)
                if saved.get('raw_response'):
                    candidate,records=normalize(complete_audit_items(saved['raw_response']))
                    if candidate!=saved['candidate']:
                        saved.update(candidate=candidate,layout_binding_records=records)
                        saved.pop('fact_data_point_ids',None)
                        write_json(cached,saved)
            if not cached.exists():
                input_sha=digest(json.dumps({k:v for k,v in data.items() if k!='_progress'},ensure_ascii=False).encode())
                for saved_path in sorted((output/'20-extraction/report-runs').glob('*.json'),key=lambda p:p.stat().st_mtime,reverse=True):
                    saved=read_json(saved_path)
                    if saved.get('stage')=='audit-report' and saved.get('input_sha256')==input_sha and saved.get('raw_response'):
                        try:candidate,records=normalize(complete_audit_items(saved['raw_response']))
                        except (ValueError,KeyError,TypeError):continue
                        saved.update(candidate=candidate,status='success',layout_binding_records=records,reprocessed_saved_reply=True)
                        saved.pop('fact_data_point_ids',None);write_json(cached,saved);break
            if cached.exists() and read_json(cached).get('input_sha256')==digest(json.dumps({k:v for k,v in data.items() if k!='_progress'},ensure_ascii=False).encode()):
                part=read_json(cached)
            else:part=qwen_stage(output,'audit-report',data,config,lambda v:None,f'audit-part-{i+1:03}',normalizer=normalize)
            part=materialize_report(output,part,current_name=f'audit-part-{i+1:03}',append_only=True)
            ids=part['fact_data_point_ids'];all_ids+=ids
            def resolve(r):return ids[int(r[5:])] if r.startswith('fact:') else r
            for c in part['candidate'].get('calculations',[]):
                try:checks.append(dict(operation=c['operation'],input_ids=[resolve(r) for r in c['input_refs']],result_id=resolve(c['result_ref'])))
                except (IndexError,ValueError,KeyError):continue
        except (RuntimeError,ValueError,KeyError,TypeError) as exc:issues.append({'stage':'audit-report','batch':i+1,'error':str(exc)})
    points={p.stem:read_json(p) for p in (output/'20-extraction/data-points').glob('D*.json')}
    # Explicit named totals can be checked from the transcribed components without model array offsets.
    for pid in all_ids:
        target=points[pid];name=target['metric']
        if not re.search(r'合计|合共',name):continue
        terms=[x.strip() for x in re.split(r'与|和|、|及',re.sub(r'合计.*$|合共.*$','',name)) if x.strip()]
        if len(terms)<2:continue
        inputs=[]
        for term in terms:
            found=[p for p in points.values() if p['id'] in all_ids and p['metric']==term and p['subject']==target['subject'] and period_key(p['period'])==period_key(target['period']) and p['source_anchors']==target['source_anchors']]
            if not found:break
            inputs.append(found[0]['id'])
        if len(inputs)==len(terms):checks.append(dict(operation='sum',input_ids=inputs,result_id=pid))
    records=[];seen=set()
    for spec in checks:
        key=str(spec)
        if key in seen:continue
        seen.add(key)
        try:
            target=points[spec['result_id']]
            if spec['operation']=='sum' and not re.search(r'合计|合共|总额|总计',target['metric']):continue
            if spec['operation']=='difference' and not re.search(r'净现金|毛利|利润|差额|扣非',target['metric']):continue
            records.append(calculate(spec,points))
        except (ValueError,KeyError,ArithmeticError,TypeError) as exc:issues.append({'stage':'audit-calculation','error':str(exc)})
    for pid in all_ids:
        point=read_json(output/f'20-extraction/data-points/{pid}.json');point['audit_fact']=True
        point['audit_origin']='table' if pid in table_ids else 'prose'
        write_json(output/f'20-extraction/data-points/{pid}.json',point)
    result={'id':'audit-report','point_ids':all_ids,'calculations':records,'issues':issues,'pages':len(pages),'created_at':now()}
    write_json(output/'20-extraction/audit-report.json',result)
    return result
