"""Qwen writes report-specific content; this module only validates and stores it."""
import json
import html
import copy
import math
import re
import time
import uuid

from .gateway import completion, parse_content
from .progress import emit
from .storage import ROOT, digest, now, read_json, write_json



def method_manifest():
    from .skill_catalog import method_files
    return {p:digest((ROOT/p).read_bytes()) for p in method_files(ROOT)}


def dataset(output):
    manifest = read_json(output / "00-source/import-manifest.json")
    blocks = read_json(output / "10-normalized/block-index.json")
    if any(b['id'].startswith('src-audit-') for b in blocks):
        blocks=[b for b in blocks if b['id'].startswith('src-audit-')]+[dict(b,text='') if b['id']=='src-import-tail' else b for b in blocks if not b['id'].startswith('src-audit-')]
    cards = [read_json(p) for p in sorted((output / "20-extraction/cards").glob("*.json"))]
    return {"metadata":manifest["metadata"],"blocks":[{"id":b["id"],"text":visible_text(b["text"])} for b in blocks],
            "figures":[{k:c[k] for k in ("id","title","declared_source","source_anchors")} for c in cards if c["id"].startswith("F")],
            "tables":[{k:c[k] for k in ("id","medium","source_anchor","rows")} for c in cards if c["id"].startswith("T") and c["medium"]!="image_extraction"]}


def require_keys(value, keys):
    if not isinstance(value,dict) or not set(keys.split())<=set(value):
        raise ValueError("Object requires fields: "+keys)


def text(value):
    if not isinstance(value,str):
        raise ValueError("Expected string")


def strings(value):
    if not isinstance(value,list) or not all(isinstance(x,str) for x in value):
        raise ValueError("Expected array of strings")


def references(value, allowed):
    strings(value)
    if any(x not in allowed for x in value):
        raise ValueError("Reference to an absent ID: "+str([x for x in value if x not in allowed]))


def indices(value, length):
    if not isinstance(value,list) or any(type(i) is not int or i<0 or i>=length for i in value):
        raise ValueError("Reference index out of range")


def validate_context(candidate, data):
    require_keys(candidate,"overview author_thesis prior_narrative new_narrative trigger confirmation_signals key_metrics financial_questions source_anchors limitations figure_focus")
    for key in ("overview","author_thesis","prior_narrative","new_narrative","trigger"):
        text(candidate[key])
    for key in ("confirmation_signals","key_metrics","financial_questions","limitations"):
        strings(candidate[key])
    references(candidate["source_anchors"],{b["id"] for b in data["blocks"]})
    expected={f["id"] for f in data["figures"]}
    if not isinstance(candidate["figure_focus"],list):
        raise ValueError("Expected figure_focus list")
    ids=[]
    for item in candidate["figure_focus"]:
        require_keys(item,"figure_id question role"); text(item["question"])
        if item["role"] not in ("operating_evidence","valuation_context","disclosure_history","other"):
            raise ValueError("Invalid figure role")
        ids.append(item["figure_id"])
    references(ids,expected)


def visible_text(s):
    s=html.unescape(re.sub(r"<[^>]+>"," ",s))
    s=re.sub(r"\\([$%_~])",r"\1",s)
    return re.sub(r"\s+"," ",s).strip()


def normalized_quote(s):
    s=visible_text(s)
    s=s.replace('’',"'").replace('‘',"'").replace('“','"').replace('”','"')
    return s


def literal_numbers(value):
    visible=normalized_quote(value).replace(',','')
    # Parenthesized bare numbers in financial statements are accounting negatives.
    visible=re.sub(r'\(\s*(\d+(?:\.\d+)?)\s*\)',r'-\1',visible)
    return [float(n) for n in re.findall(r'(?<![A-Za-z0-9_.])-?\d+(?:\.\d+)?',visible)]


def bind_fact_locations(candidate,data):
    """Bind layout fields from literal source coordinates; never change a fact value."""
    result=copy.deepcopy(candidate);records=[]
    tables={t['source_anchor']:t for t in data['tables']}
    if not isinstance(result,dict) or not isinstance(result.get('facts'),list):return result,records
    for index,fact in enumerate(result['facts']):
        if not isinstance(fact,dict) or type(fact.get('value')) not in (int,float):continue
        table=tables.get(fact.get('source_anchor'));before={k:fact.get(k) for k in ('table_id','cell')}
        if table is None:
            fact.update(table_id=None,cell=None)
        else:
            matches=[]
            for row,values in enumerate(table['rows']):
                for col,value in enumerate(values):
                    nums=literal_numbers(value)
                    if any(math.isclose(fact['value'],n,rel_tol=1e-10,abs_tol=1e-10) for n in nums):matches.append([row,col])
            matching_rows=[cell for cell in matches if len(normalized_quote(table['rows'][cell[0]][0]))>2 and normalized_quote(table['rows'][cell[0]][0]) in normalized_quote(fact.get('quote',''))]
            if matching_rows:matches=matching_rows
            if fact.get('cell') in matches:
                fact['table_id']=table['id']
            elif len(matches)==1:
                fact.update(table_id=table['id'],cell=matches[0])
        after={k:fact.get(k) for k in ('table_id','cell')}
        if before!=after:records.append({'fact_index':index,'before':before,'after':after,'reason':'source anchor and literal cell value determine original-table coordinates; no numerical value changed'})
    return result,records


def validate_report(candidate, data, point_ids):
    require_keys(candidate,"overview claims facts financial_checks research_methods chart_requests unresolved")
    text(candidate["overview"]); strings(candidate["unresolved"])
    validate_prose_numbers(candidate['overview'],' '.join(b['text'] for b in data['blocks']))
    for key in ("claims","facts","financial_checks","research_methods","chart_requests"):
        if not isinstance(candidate[key],list):
            raise ValueError(key+" must be an array")
    blocks={b["id"]:b["text"] for b in data["blocks"]}
    figures={f["id"] for f in data["figures"]}
    tables={t["id"]:t for t in data["tables"]}
    numeric_errors=[]
    for fact in candidate["facts"]:
        require_keys(fact,"subject metric period unit value content_type source_anchor quote table_id cell")
        for key in ("subject","metric","period","unit","quote"):
            text(fact[key])
            if not fact[key].strip() or fact[key].lower()=="unknown":
                raise ValueError("Incomplete fact: "+key)
        if type(fact["value"]) not in (int,float) or not math.isfinite(fact["value"]):
            raise ValueError("Invalid fact number")
        if fact["content_type"] not in ("actual","forecast","report_author_estimate","unknown"):
            raise ValueError("Invalid content_type")
        block=blocks.get(fact["source_anchor"])
        if block is None or normalized_quote(fact["quote"]) not in normalized_quote(block):
            raise ValueError("Fact quote is not verbatim in "+fact["source_anchor"]+": "+fact["quote"][:160])
        numbers=literal_numbers(fact['quote'])
        if not any(math.isclose(fact["value"],n,rel_tol=1e-10,abs_tol=1e-10) for n in numbers):
            numeric_errors.append({'metric':fact['metric'],'value':fact['value'],'quote':fact['quote'][:160],'visible_numbers':numbers})
        if fact["table_id"] is not None:
            table=tables.get(fact["table_id"]); cell=fact["cell"]
            if not table or table["source_anchor"]!=fact["source_anchor"] or not isinstance(cell,list) or len(cell)!=2 or any(type(i) is not int or i<0 for i in cell):
                raise ValueError("Invalid table cell reference")
            if cell[0]>=len(table["rows"]) or cell[1]>=len(table["rows"][cell[0]]):
                raise ValueError("Table cell out of range")
            cell_numbers=literal_numbers(table['rows'][cell[0]][cell[1]])
            if not any(math.isclose(fact["value"],n) for n in cell_numbers):
                raise ValueError("Value does not occur in referenced table cell")
        elif fact["cell"] is not None:
            raise ValueError("Cell requires a table ID")
    if numeric_errors:
        raise ValueError('Fact values must match their literal quotes; remove qualitative or derived facts: '+json.dumps(numeric_errors,ensure_ascii=False))
    for claim in candidate["claims"]:
        require_keys(claim,"title statement attribution support_status reasoning source_anchors figure_ids point_ids fact_indices assumptions counter_evidence validation_signals missing_evidence")
        for key in ("title","statement","reasoning"):
            text(claim[key])
        if claim["attribution"] not in ("report_author_view","cufelo_inference") or claim["support_status"] not in ("supported","weakened","conflicted","insufficient"):
            raise ValueError("Invalid claim attribution/status")
        references(claim["source_anchors"],blocks); references(claim["figure_ids"],figures); references(claim["point_ids"],point_ids)
        if not claim["source_anchors"]:
            raise ValueError("Every claim must reference report text")
        cited=' '.join(blocks[a] for a in claim['source_anchors'])
        selected=[p for p in data.get('available_points',[]) if p['id'] in claim['point_ids']]
        cited+=' '+json.dumps(selected,ensure_ascii=False)
        cited+=' '+' '.join(str(p['value'])+p['unit'] for p in selected)
        if not data.get('defer_claim_numbers'):
            for key in ('title','statement','reasoning'):validate_prose_numbers(claim[key],cited)
        from .claim_evidence import TOKEN
        inline_ids=set(TOKEN.findall(claim['statement']+' '+claim['reasoning']))
        if not inline_ids.issubset(set(claim['point_ids'])):
            raise ValueError('Inline data must refer to this claim point_ids')
        prose=claim['title']+' '+claim['statement']
        if re.search(r'(?:clients|customers)[^.]{0,120}market share gain',cited,re.I) and re.search(r'市场份额|market share',prose,re.I) and not re.search(r'客户|clients|customers',prose,re.I):
            raise ValueError('Cited source attributes market-share gains to clients; explicitly retain the customer subject or remove the ambiguous issuer-share assertion')
        indices(claim["fact_indices"],len(candidate["facts"]))
        for key in ("assumptions","counter_evidence","validation_signals","missing_evidence"):
            strings(claim[key])
    for check in candidate["financial_checks"]:
        require_keys(check,"claim_index question status reason source_anchors point_ids fact_indices missing_evidence")
        indices([check["claim_index"]],len(candidate["claims"]))
        text(check["question"]);text(check["reason"]);strings(check["missing_evidence"])
        references(check["source_anchors"],blocks);references(check["point_ids"],point_ids);indices(check["fact_indices"],len(candidate["facts"]))
        if check["status"] not in ("supported","weakened","conflicted","insufficient"):
            raise ValueError("Invalid financial support status")
        if check["status"]!="insufficient" and not (check["point_ids"] or check["fact_indices"]):
            raise ValueError("Financial check lacks cited data")
    for method in candidate["research_methods"]:
        require_keys(method,"question metrics why benchmark story_role failure_modes claim_indices source_anchors")
        for key in ("question","why","benchmark","story_role"):text(method[key])
        strings(method["metrics"]);strings(method["failure_modes"])
        indices(method["claim_indices"],len(candidate["claims"]));references(method["source_anchors"],blocks)
    for chart in candidate["chart_requests"]:
        require_keys(chart,"question kind figure_ids point_ids fact_indices reason missing_evidence")
        text(chart["question"]);text(chart["reason"]);strings(chart["missing_evidence"])
        if chart["kind"] not in ("bar","line","scatter","none"):raise ValueError("Invalid chart kind")
        references(chart["figure_ids"],figures);references(chart["point_ids"],point_ids);indices(chart["fact_indices"],len(candidate["facts"]))


def validate_prose_numbers(prose, evidence):
    """Check explicit financial measurements, not every digit in ordinary prose.

    Years, quarter labels, process nodes and enumerations are writing context.
    Exact data transcription is validated separately against its quote and cell.
    """
    def numbers(s):return [float(n) for n in re.findall(r'(?<![A-Za-z0-9_.])-?\d+(?:\.\d+)?',s.replace(',',''))]
    allowed=numbers(evidence)
    number_pattern=r'-?\d+(?:,\d{3})*(?:\.\d+)?'
    monetary=r'(?:US\$|HK\$|USD|HKD|RMB|CNY|\$|￥)\s*('+number_pattern+r')|('+number_pattern+r')\s*(?:[百千万亿]*(?:美元|港元|人民币|元)|billion|million)'
    for match in re.finditer(monetary,prose,re.I):
        number=float((match[1] or match[2]).replace(',',''))
        if not any(math.isclose(number,n,rel_tol=1e-10,abs_tol=1e-10) for n in allowed):
            raise ValueError('Unsupported monetary value in prose: '+str(number))
    # A revenue number cannot be repurposed as an unsupported percentage.
    try:
        obj=json.loads(evidence)
        if isinstance(obj,dict) and obj.get('unit') in ('%','％') and type(obj.get('value')) in (float,int):
            evidence+=' '+str(obj['value'])+'%'
    except (ValueError,TypeError):pass
    allowed_percent=[float(n) for n in re.findall(r'(-?\d+(?:\.\d+)?)\s*[%％]',evidence)]
    for n in re.findall(r'(-?\d+(?:\.\d+)?)\s*[%％]',prose):
        if float(n) not in allowed_percent:raise ValueError('Unsupported percentage in prose: '+n)


def salvage_report(candidate,data,point_ids):
    """Keep independently valid model records; rejected content stays in audit history."""
    if not isinstance(candidate,dict):raise ValueError('Expected report object')
    clean={'overview':'','claims':[],'facts':[],'financial_checks':[], 'research_methods':[], 'chart_requests':[], 'unresolved':[]}
    records=[]
    if isinstance(candidate.get('overview'),str):
        try:validate_prose_numbers(candidate['overview'],' '.join(b['text'] for b in data['blocks']));clean['overview']=candidate['overview']
        except ValueError as exc:records.append({'kind':'overview','error':str(exc)})
    clean['unresolved']=[s for s in candidate.get('unresolved',[]) if isinstance(s,str)] if isinstance(candidate.get('unresolved'),list) else []
    mappings={'facts':{},'claims':{}}
    for kind in ('facts','claims','financial_checks','research_methods','chart_requests'):
        rows=candidate.get(kind,[])
        if not isinstance(rows,list):records.append({'kind':kind,'error':'Expected array'});continue
        for index,row in enumerate(rows):
            try:
                row=copy.deepcopy(row)
                if not isinstance(row,dict):raise ValueError('Expected object')
                if 'fact_indices' in row:row['fact_indices']=[mappings['facts'][i] for i in row['fact_indices']]
                if 'claim_indices' in row:row['claim_indices']=[mappings['claims'][i] for i in row['claim_indices']]
                if 'claim_index' in row:row['claim_index']=mappings['claims'][row['claim_index']]
                trial=copy.deepcopy(clean);trial[kind].append(row)
                validate_report(trial,data,point_ids)
                if kind in mappings:mappings[kind][index]=len(clean[kind])
                clean[kind].append(row)
            except (ValueError,KeyError,TypeError,IndexError) as exc:
                records.append({'kind':kind,'index':index,'error':str(exc)})
    return clean,records


def qwen_stage(output, stage, data, config, validator, cache_name=None, normalizer=None):
    emit(stage,item=cache_name or '',phase='preparing',detail='准备任务材料',**data.get('_progress',{}))
    from .personal_skills import SELECTION
    prompt=(ROOT / f"prompts/{stage}-v2.md").read_text(encoding="utf-8")
    if SELECTION.get() is None:prompt+='\n'+(ROOT / 'prompts/adapters/research-methods-v2.md').read_text(encoding='utf-8')
    from .skill_catalog import extension_context
    prompt+=extension_context(ROOT)
    if stage in ('synthesize-report','summarize-home','explain-evidence'):
        prompt+='\n表达规则：年份、季度、技术节点和编号可自然表述，不要为了规避数字检查而删掉上下文。金额和比例仍必须来自引用材料；无法确认时说明缺项，不编造数值。'
    if stage=='summarize-home':
        prompt+='\n优先简短解释图意与用途。可保留有输入依据的年份和指标名称；不要写模型、调用过程或人工复核提示。'
    if stage=='synthesize-report':
        prompt+='\n优先精炼论述；有引用依据的年份、季度和技术节点允许保留，不凭空添加数值。不要写模型、调用过程或人工复核提示。'
    payload=json.dumps({k:v for k,v in data.items() if k!='_progress'},ensure_ascii=False)
    config=dict(config,max_output_tokens=5000 if stage=="plan-report" else 6000,timeout_seconds=max(180,config["timeout_seconds"]))
    if stage=='extract-text-facts':config.update(enable_thinking=False,max_output_tokens=6500)
    if stage=='audit-report':config.update(enable_thinking=False,max_output_tokens=12000,timeout_seconds=120,retries=0)
    if stage=='explain-evidence':config.update(enable_thinking=False,max_output_tokens=2400,timeout_seconds=90,retries=0)
    if stage=='summarize-home':config.update(enable_thinking=False,max_output_tokens=2600,timeout_seconds=40,retries=0)
    fingerprint=digest((prompt+payload+json.dumps(config,sort_keys=True)).encode())
    current=output / f"20-extraction/{cache_name or ('report-context' if stage=='plan-report' else 'report-analysis')}.json"
    cached_failure='';cached_candidate=None
    if stage=='plan-report' and (not current.exists() or read_json(current)['fingerprint']!=fingerprint):
        for path in sorted((output/'20-extraction/report-runs').glob('*.json')):
            archived=read_json(path)
            if archived.get('fingerprint')==fingerprint and archived['status']=='success':
                validator(archived['candidate']);write_json(current,archived);break
    if current.exists():
        result=read_json(current)
        if result["fingerprint"]==fingerprint:
            try:validator(result['candidate'])
            except (ValueError,KeyError,TypeError) as exc:
                cached_failure=str(exc);cached_candidate=result['candidate']
                print(stage+': cached output needs revalidation repair',flush=True)
            else:
                emit(phase='cached',detail='使用已完成结果');print(stage+": cached",flush=True);return result
    failure=cached_failure;previous_candidate=cached_candidate
    model_label='DSH DeepSeek' if config.get('base_url')=='dsh://host' else '千问'
    # Reader prose is optional: one request, keep valid rows, never regenerate a batch.
    attempts=1 if stage in ('audit-report','explain-evidence','summarize-home','link-report-numbers','label-source-links') else 2
    for repair in range(attempts):
        run_id="RA-"+uuid.uuid4().hex[:12]
        run={"id":run_id,"stage":stage,"created_at":now(),"model":config["model"],"base_url":config["base_url"],
             "config":{k:config[k] for k in ('model','base_url','enable_thinking','max_output_tokens','timeout_seconds','retries') if k in config},
             "prompt_version":stage+"-v2","prompt_sha256":digest(prompt.encode()),"input_sha256":digest(payload.encode()),
             "fingerprint":fingerprint,"methods":method_manifest(),"status":"failed","repair_index":repair}
        start=time.monotonic()
        try:
            emit(phase='requesting',attempt=repair+1,detail=f'等待{model_label}返回' if repair==0 else f'请{model_label}修正本次结果')
            user_data=payload+("\n上次输出被校验拒绝，请重新生成整个 JSON。错误："+failure if failure else "")
            if failure and previous_candidate is not None:
                user_data+='\n上次被拒绝的候选（仅供纠错，不是事实来源）：'+json.dumps(previous_candidate,ensure_ascii=False)
            response,retries=completion(config,prompt,user_text=user_data)
            run.update(raw_response=response,usage=response.get("usage",{}),retry_count=retries,output_sha256=digest(json.dumps(response,sort_keys=True).encode()))
            # Keep received evidence even if a later processing bug interrupts this run.
            write_json(output / f"20-extraction/report-runs/{run_id}.json",run)
            if stage=='audit-report':
                from .report_audit import complete_audit_items
                candidate=complete_audit_items(response)
            else:candidate=parse_content(response)
            emit(phase='validating',detail='已收到回复，检查数据和引用')
            if normalizer is not None:
                candidate,records=normalizer(candidate);run['layout_binding_records']=records
            previous_candidate=candidate;validator(candidate)
            run.update(status="success",candidate=candidate)
        except (ValueError,KeyError,TypeError,RuntimeError) as exc:
            failure=str(exc) if isinstance(exc,(ValueError,RuntimeError)) else type(exc).__name__
            run["error"]=failure[:3000]
        run["elapsed_seconds"]=round(time.monotonic()-start,3)
        write_json(output / f"20-extraction/report-runs/{run_id}.json",run)
        write_json(output / f"runs/{run_id}.json",{k:v for k,v in run.items() if k not in ("raw_response","candidate")})
        if run["status"]=="success":
            emit(phase='completed',detail='本步骤已完成')
            write_json(current,run);print(stage+": success",flush=True);return run
        print(stage+": rejected; "+run["error"][:180],flush=True)
        emit(phase='repairing' if repair+1<attempts else 'incomplete',detail=f'请{model_label}修正本次结果' if repair+1<attempts else '本项暂缺，继续其他内容')
        if stage=='summarize-home' and isinstance(failure,str) and ('API transport failed:' in failure or failure.startswith('HTTP ')):
            break
    raise RuntimeError(stage+" failed after bounded repair; see report-runs")


def plan_report(output, config):
    data=dataset(output)
    if len(json.dumps(data,ensure_ascii=False))>35000:
        chunks=[];group=[];size=0
        for block in data["blocks"]:
            if size+len(block["text"])>13000 and group:
                chunks.append(group);group=[];size=0
            group.append(block);size+=len(block["text"])
        if group:chunks.append(group)
        summaries=[]
        for i,group in enumerate(chunks):
            anchors={b["id"] for b in group}
            part={"metadata":data["metadata"],"blocks":group,
                  "_progress":{"current":i+1,"total":len(chunks)},
                  "figures":[f for f in data["figures"] if anchors.intersection(f["source_anchors"])],
                  "tables":[t for t in data["tables"] if t["source_anchor"] in anchors],
                  "reading_scope":"全文分段阅读；本段没有的证据明确标缺失。"}
            result=qwen_stage(output,"plan-report",part,config,lambda c:validate_context(c,part),f"context-part-{i+1:03}")
            summaries.append(result["candidate"])
        data={"metadata":data["metadata"],"figures":data["figures"],"tables":[],
              "blocks":[{"id":b["id"],"text":"原文已在分段阅读中提供"} for b in data["blocks"]],
              "full_report_chunk_summaries":summaries}
    return qwen_stage(output,"plan-report",data,config,lambda c:validate_context(c,data))


def analyze_report(output, config):
    data=dataset(output)
    audit=output/'20-extraction/audit-report.json'
    complete=data
    data['source_anchor_registry']=[b['id'] for b in data['blocks']]
    data["research_context"]=read_json(output / "20-extraction/report-context.json")["candidate"]
    if len(json.dumps(data,ensure_ascii=False))>100000:
        selected=set(data["research_context"]["source_anchors"])
        table_anchors={t['source_anchor'] for t in data['tables']}
        financial=[b['id'] for b in data['blocks'] if b['id'] in table_anchors and re.search(r'cash flow statement|balance sheet|income statement',b['text'],re.I) and len(re.findall(r'\d+',b['text']))>10]
        selected.update(financial[:3])
        data=dict(data,blocks=[b for b in data["blocks"] if b["id"] in selected],tables=[t for t in data["tables"] if t["source_anchor"] in selected],
                  reading_scope="全文已由千问分段阅读。此处提供全文综合上下文及相关原文；只从实际提供的原文提取数字。")
        data['full_report_chunk_summaries']=[read_json(p)['candidate'] for p in sorted((output/'20-extraction').glob('context-part-*.json'))]
    points=[read_json(p) for p in sorted((output / "20-extraction/data-points").glob("D*.json"))]
    points=[p for p in points if p['record_status']=='active']
    error_ids=set()
    if audit.exists():
        from .reader_errors import collect_errors
        audit_record=read_json(audit)
        errors,_=collect_errors({p['id']:p for p in points},audit_record.get('calculations',[]))
        error_ids={pid for row in errors for pid in row['point_ids']}
        data['audit_findings']={'pages':audit_record['pages'],'fact_count':len(audit_record['point_ids']),'confirmed_errors':errors}
    fields=('id','figure_id','subject','metric','period','unit','value','content_type','value_quality','review_status','provenance_status')
    data['image_points']=[{k:p[k] for k in fields} for p in points if p.get('source_kind','image')=='image']
    data['text_points']=[dict({k:p[k] for k in fields},quote=p['quote'],source_anchors=p['source_anchors']) for p in points if p.get('source_kind')=='text' and (p.get('audit_origin')!='table' or p['id'] in error_ids)]
    data["image_interpretations"]=[]
    for f in data["figures"]:
        card=read_json(output / f"20-extraction/cards/{f['id']}.json")
        if card.get("latest_vision_run_id"):
            run=read_json(output / f"20-extraction/vision-runs/{f['id']}/{card['latest_vision_run_id']}.json")
            data["image_interpretations"].append({"figure_id":f["id"],"interpretation":run["candidate"]["analysis"],"limitations":run["candidate"]["limitations"]})
    if len(json.dumps(data,ensure_ascii=False))>38000:
        chosen=[]
        for figure in data['figures']:
            group=[p for p in data['image_points'] if p['figure_id']==figure['id']]
            chosen.extend(group[:1]+group[-1:] if len(group)>2 else group)
        data['image_points']=chosen
        for item in data['image_interpretations']:
            original=item['interpretation']
            item['interpretation']={k:original[k] for k in ('claim','reasoning','financial_status','missing_evidence')}
            item['interpretation']['reasoning']=original['reasoning'][:250]
            item['limitations']=item['limitations'][:3]
        data['reading_scope']=data.get('reading_scope','')+'；汇总仅提供各图部分重点数据，完整图像读数另存；不得声称完整数字化。'
    allowed_points={p['id'] for p in data['image_points']+data['text_points']}
    complete['available_points']=data['image_points']+data['text_points']
    # Literal measurements are bound separately; an unresolved number must not erase an argument.
    complete['defer_claim_numbers']=True
    def validate(c):
        validate_report(c,complete,allowed_points)
        if c['facts']:raise ValueError('Text numbers were already extracted as D IDs: facts must be []; cite point_ids instead')
    def normalize(c):
        # Synthesis must cite existing D records, never materialize duplicate numbers.
        c=copy.deepcopy(c)
        if isinstance(c,dict):c['facts']=[]
        return salvage_report(c,complete,allowed_points)
    run=qwen_stage(output,"synthesize-report",data,config,validate,normalizer=normalize)
    return link_report_numbers(output,config,run)


def link_report_numbers(output,config,run=None):
    """Bind remaining literal measurements in one batch, without rewriting viewpoints."""
    from .claim_evidence import TOKEN, MEASUREMENT
    run=run or read_json(output/'20-extraction/report-analysis.json')
    claims=run['candidate']['claims'];mentions=[]
    for i,c in enumerate(claims):
        for field in ('statement','reasoning'):
            prose=TOKEN.sub('',c[field])
            mentions.extend(dict(claim_index=i,field=field,literal=m[0]) for m in MEASUREMENT.finditer(prose))
    if not mentions:return run
    data=dataset(output)
    points={p.stem:read_json(p) for p in (output/'20-extraction/data-points').glob('D*.json')}
    data.update(claims=claims,numeric_mentions=mentions,points=[p for p in points.values() if p['record_status']=='active'])
    def validate(value):
        require_keys(value,'facts replacements')
        harness=dict(overview='',claims=[],facts=value['facts'],financial_checks=[],research_methods=[],chart_requests=[],unresolved=[])
        validate_report(harness,data,set(points))
        for row in value['replacements']:
            marker={k:row[k] for k in ('claim_index','field','literal')}
            if marker not in mentions:raise ValueError('Numeric binding must match an actual prose span')
            dp=points[row['point_id']] if row.get('point_id') else value['facts'][row['fact_index']]
            from .claim_evidence import numeric_span_matches
            if not numeric_span_matches(dp,row['literal']):raise ValueError('Numeric binding value or currency differs')
    def normalize(value):
        fixed,records=bind_fact_locations(value,data)
        # Invalid bindings are isolated; no whole-report regeneration.
        good=[];facts=[];mapping={}
        for i,fact in enumerate(fixed.get('facts',[])):
            try:
                validate(dict(facts=[fact],replacements=[]));mapping[i]=len(facts);facts.append(fact)
            except (ValueError,KeyError,TypeError) as exc:records.append({'kind':'inline_fact','index':i,'error':str(exc)})
        for row in fixed.get('replacements',[]):
            try:
                if not row.get('point_id'):row['fact_index']=mapping[row['fact_index']]
                validate(dict(facts=facts,replacements=[row]));good.append(row)
            except (ValueError,KeyError,TypeError,IndexError) as exc:records.append({'kind':'inline_binding','error':str(exc)})
        return dict(facts=facts,replacements=good),records
    try:
        linked=qwen_stage(output,'link-report-numbers',data,dict(config,retries=0),validate,'inline-numbers',normalizer=normalize)
    except (RuntimeError,ValueError):return run
    linked=materialize_report(output,linked,current_name='inline-numbers',append_only=True)
    for row in linked['candidate']['replacements']:
        pid=row.get('point_id') or linked['fact_data_point_ids'][row['fact_index']]
        c=claims[row['claim_index']]
        c[row['field']]=c[row['field']].replace(row['literal'],'{{'+pid+'}}')
        if pid not in c['point_ids']:c['point_ids'].append(pid)
    run['inline_link_run_id']=linked['id']
    write_json(output/'20-extraction/report-analysis.json',run)
    write_json(output/f"20-extraction/report-runs/{run['id']}.json",run)
    return run


def rebind_saved_report(output,config):
    """Reprocess saved model synthesis under current binding rules, never author replacement views."""
    run=read_json(output/'20-extraction/report-analysis.json')
    data=dataset(output)
    points=[read_json(p) for p in (output/'20-extraction/data-points').glob('D*.json')]
    data.update(available_points=points,defer_claim_numbers=True)
    candidate,records=salvage_report(parse_content(run['raw_response']),data,{p['id'] for p in points})
    run.update(candidate=candidate,layout_binding_records=records)
    write_json(output/'20-extraction/report-analysis.json',run)
    return materialize_report(output,link_report_numbers(output,config,run))


def extract_text_facts(output,config):
    data=dataset(output)
    context=read_json(output/'20-extraction/report-context.json')['candidate']
    data=dict(data,research_context=context)
    def validate(c):
        require_keys(c,'facts')
        # Reuse fact validation with a disposable generic harness; no report conclusion is authored here.
        harness={'overview':'','claims':[{'title':'','statement':'','reasoning':'','attribution':'cufelo_inference','support_status':'insufficient','source_anchors':[data['blocks'][0]['id']],
                 'figure_ids':[],'point_ids':[],'fact_indices':[],'assumptions':[],'counter_evidence':[],'validation_signals':[],'missing_evidence':[]}],
                 'facts':c['facts'],'financial_checks':[],'research_methods':[],'chart_requests':[],'unresolved':[]}
        validate_report(harness,data,set())
    def normalize(c):
        fixed,records=bind_fact_locations(c,data)
        accepted=[]
        for index,fact in enumerate(fixed.get('facts',[])):
            try:validate({'facts':[fact]});accepted.append(fact)
            except (ValueError,KeyError,TypeError,IndexError) as exc:records.append({'kind':'fact','index':index,'error':str(exc)})
        return {'facts':accepted},records
    run=qwen_stage(output,'extract-text-facts',data,config,validate,cache_name='text-facts',normalizer=normalize)
    return materialize_report(output,run,current_name='text-facts')


def materialize_report(output, run, current_name='report-analysis',append_only=False):
    candidate=run["candidate"]
    if run.get("fact_data_point_ids") is not None:return run
    manifest=read_json(output / "00-source/import-manifest.json")
    paths=list((output / "20-extraction/data-points").glob("D*.json"))
    def fact_key(f):
        return tuple(f.get(k) for k in ('subject','metric','period','unit','value','source_anchor'))
    reusable={fact_key(p):p for path in paths for p in [read_json(path)] if p.get('source_kind')=='text' and p['record_status']=='active'}
    wanted={fact_key(f) for f in candidate['facts']}
    for path in paths if candidate['facts'] and not append_only else []:
        previous=read_json(path)
        if previous.get("source_kind")=="text" and previous["record_status"]=="active" and not previous.get('audit_fact') and fact_key(previous) not in wanted and previous.get('source_check',{}).get('status')!='matched':
            previous["record_status"]="superseded"
            write_json(path,previous)
    next_id=max([int(p.stem[1:]) for p in paths] or [0])+1
    ids=[]
    for i,fact in enumerate(candidate["facts"]):
        if fact_key(fact) in reusable:
            ids.append(reusable[fact_key(fact)]['id']);continue
        point_id=f"D{next_id+i:04}"; ids.append(point_id)
        dp=dict(fact,id=point_id,report_id=manifest["report_id"],revision_id=manifest["revision_id"],source_kind="text",
                source_anchors=[fact["source_anchor"]],figure_id=None,table_ids=[fact["table_id"]] if fact["table_id"] else [],
                vision_run_id=None,image_sha256=None,analysis_run_id=run["id"],read_method="table_cell" if fact["table_id"] else "text_quote",
                region=None,interval=None,estimate_basis="不适用",display_decimals=6,value_quality="exact",review_status="pending",
                provenance_status="not_searched",provenance_attempt_ids=[],provenance_match_ids=[],record_status="active",current_source="report",declared_source="研报列示；外部原始来源未核验")
        from .financial_units import printed_unit
        dp['unit']=printed_unit(dp['metric'],dp.get('quote',''),dp['unit'])
        write_json(output / f"20-extraction/data-points/{point_id}.json",dp)
        if fact["table_id"]:
            path=output / f"20-extraction/cards/{fact['table_id']}.json";card=read_json(path)
            card["data_point_ids"].append(point_id);write_json(path,card)
    run["fact_data_point_ids"]=ids
    write_json(output / f"20-extraction/{current_name}.json",run)
    write_json(output / f"20-extraction/report-runs/{run['id']}.json",run)
    return run
