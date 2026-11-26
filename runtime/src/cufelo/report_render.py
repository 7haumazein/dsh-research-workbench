"""Only renders Qwen JSON. No company-specific conclusions are present here."""
import html
from .claim_evidence import linked_prose, save_calculations, MEASUREMENT, data_link

from .storage import digest, read_json, write_json, write_text

def matching_table_ids(point,cards):
    """Locate literal original-table quotations without inventing numeric matches."""
    import re
    quote=point.get('quote','')
    existing=list(point.get('table_ids',[]))
    normalize=lambda text:re.sub(r'[\s*_]','',text)
    needle=normalize(quote)
    def matches(card):
        raw=card.get('raw_table','')
        if '|' in quote or re.search(r'<(?:table|tr|td)\b',quote,re.I):return bool(needle and needle in normalize(raw))
        # HTML converters may emit a complete metric/value cell as plain text.
        # Accept that exact cell, never a bare number occurring elsewhere.
        cells=re.findall(r'<t[dh]\b[^>]*>(.*?)</t[dh]>',raw,re.I|re.S)
        return bool(re.search(r'[A-Za-z\u4e00-\u9fff]',quote) and any(needle==normalize(html.unescape(re.sub(r'<[^>]+>','',cell))) for cell in cells))
    return list(dict.fromkeys(existing+[tid for tid,card in cards.items() if tid.startswith('T') and matches(card)]))


def table_heading(value):
    """Remove PDF template markers from display labels, preserving source tables."""
    import re
    text=html.unescape(str(value))
    def template(match):
        segment=match[0]
        latin=''.join(re.findall(r'[A-Za-z_]+',segment))
        if latin.lower().startswith('table_'):
            return re.sub(r'[A-Za-z_\[\]]','',segment)
        return segment
    text=re.sub(r'\[[^\]|]*(?:\]|(?=\|)|$)',template,text)
    text=re.sub(r'<[^>]+>','',text)
    return re.sub(r'[\s|]+',' ',text).strip()


def filing_links(output,ids,points):
    """Expose already bound issuer filings directly beside the relevant viewpoint."""
    links=[];seen=set()
    for pid in ids:
        point=points[pid];record=point.get('source_check') or {}
        for entry in record.get('evidence_inputs') or [record]:
            sid=entry.get('source_id')
            if not sid or not entry.get('quote'):continue
            path=output/f'20-extraction/sources/{sid}.json'
            if not path.is_file():continue
            doc=read_json(path)
            if doc.get('source_kind')!='issuer_filing' or not doc.get('url'):continue
            if not any(entry['quote'] in c.get('text','') for c in doc.get('chunks',[])):continue
            page=entry.get('page');url=doc['url'].split('#')[0]+('#page='+str(page) if page else '')
            key=(url,point['metric'])
            if key in seen:continue
            seen.add(key)
            label=point['metric']+' · 财报原文'+('第'+str(page)+'页' if page else '')
            links.append('['+label+']('+url.replace(')','%29')+')')
    return '财报依据：'+'；'.join(links)+'\n\n' if links else ''


def table_links(table_ids, cards):
    """Different extraction IDs can refer to the very same original table."""
    from .export import wiki
    import re
    seen=set();links=[]
    for tid in table_ids:
        card=cards.get(tid,{})
        rows=card.get('rows') or []
        key=tuple(tuple(re.sub(r'\s+','',str(cell)) for cell in row if str(cell).strip()) for row in rows) if rows else ('id',tid)
        if key in seen:continue
        seen.add(key)
        headers='、'.join(filter(None,(table_heading(cell) for cell in (rows[0] if rows else [])[:3])))
        label='查看原表：'+headers if headers else '查看原表（'+tid+'）'
        links.append('- '+wiki('卡片/原表/'+tid,label))
    return '\n'.join(links)+ ('\n' if links else '')


def render_report(output,vault,link_map):
    from .export import wiki
    run=read_json(output / "20-extraction/report-analysis.json")
    candidate=run["candidate"]
    manifest=read_json(output / "00-source/import-manifest.json")
    context=read_json(output / "20-extraction/report-context.json")
    point_ids=run["fact_data_point_ids"]
    points={p.stem:read_json(p) for p in (output / "20-extraction/data-points").glob("D*.json")}
    calculations=save_calculations(output,candidate['claims'],points)
    from .reader_errors import collect_errors,error_summary
    errors,annotations=collect_errors(points,calculations)
    write_json(output/'20-extraction/reader-errors.json',{'errors':errors,'annotations':annotations})
    write_json(vault/'_meta/reader-errors.json',{'errors':errors,'annotations':annotations})
    write_json(vault/'_meta/calculation-checks.json',calculations)
    summaries_path=output/'20-extraction/home-figure-summaries.json'
    summaries={r['id']:r for r in read_json(summaries_path)['candidate']['figures']} if summaries_path.exists() else {}
    point_summaries={r['id']:r for r in read_json(summaries_path)['candidate'].get('points',[])} if summaries_path.exists() else {}
    reader_path=output/'20-extraction/reader-explanations.json'
    saved_summaries=read_json(reader_path)['figures'] if reader_path.exists() else {}
    saved_points=read_json(reader_path)['points'] if reader_path.exists() else {}
    cards={p.stem:read_json(p) for p in (output/'20-extraction/cards').glob('*.json')}
    blocks={b['id']:b['text'] for b in read_json(output/'10-normalized/block-index.json')}
    from .source_links import SourceLinks
    source_links=SourceLinks(output)
    labels_path=output/'20-extraction/source-link-labels.json'
    mention_labels={r['id']:r for r in read_json(labels_path)['candidate'].get('mentions',[])} if labels_path.exists() else {}
    unresolved_numbers=[]
    def prose(value,claim,cid,field):
        def unresolved(match):
            index=len(unresolved_numbers)+1
            page=f'来源/正文数字/{cid}-{field}-{index}'
            descriptor=mention_labels.get(f'{cid}-{field}-{index}',{})
            subject=descriptor.get('subject') or manifest['metadata'].get('subject') or manifest['report_id']
            metric=descriptor.get('metric') or claim['title']+'中的数值'
            period=descriptor.get('period') or '未明确'
            unresolved_numbers.append(dict(claim_id=cid,field=field,literal=match[0],page=page,status='unbound',subject=subject,metric=metric,period=period))
            from .data_page import data_header,source_section
            # An unbound D reference does not mean the report itself lacks the value.
            import re
            literal=re.sub(r'\s+','',match[0])
            located=any(literal in re.sub(r'[\s*_]','',blocks.get(anchor,'')) for anchor in claim['source_anchors'])
            body=data_header(subject,metric,period,match[0])+source_section('出处为原研报。暂未完成外部数值核对。' if located else '未找到对应来源。')
            if located and re.fullmatch(r'\d+(?:\.\d+)?\s*[%％]',match[0]) and re.search(r'同比|增速|增长率',metric):
                from .financial_growth import saved_financial_growth
                from .source_check import source_markdown, decimal
                synthetic=dict(id='mention:'+page,subject=subject,metric=metric,period=period,value=float(decimal(match[0])),unit='%' if '%' in match[0] or '％' in match[0] else '',quote=match[0],content_type='actual',value_quality='exact')
                bound=saved_financial_growth(output,synthetic,points)
                if bound:
                    synthetic['source_check']=bound
                    unresolved_numbers[-1].update(status='derived_from_original',source_check=bound)
                    body=data_header(subject,metric,period,match[0])+source_markdown(output,synthetic)
            body+='## 原文证据 · 正文段落\n\n'
            for anchor in claim['source_anchors']:
                body+='#### '+source_links.label(anchor)+'\n\n'+blocks.get(anchor,'')+'\n\n'+source_links.links([anchor])+'\n\n'
            if descriptor.get('explanation'):body+='## 核心解释\n\n'+descriptor['explanation']+'\n\n'
            write_text(vault/(page+'.md'),body)
            return wiki(page,match[0])
        return linked_prose(MEASUREMENT.sub(unresolved,value),points,annotations=annotations)
    def refs(item):
        ids=list(dict.fromkeys(item.get("point_ids",[])+[point_ids[i] for i in item.get("fact_indices",[])]))
        links=[wiki("数据/"+pid,pid) for pid in ids]
        links += [wiki("卡片/原图/"+fid,fid) for fid in item.get("figure_ids",[])]
        if item.get('source_anchors'):links.append(source_links.links(item['source_anchors']))
        return " · ".join(links),ids
    metadata=manifest["metadata"]
    title=metadata.get("subject",manifest["report_id"])
    overview_points={pid for c in candidate['claims'] for pid in c['point_ids']} | {pid for pid,p in points.items() if p.get('source_kind')=='text' and p['record_status']=='active'}
    def overview_number(m):
        from .claim_evidence import numeric_span_matches
        matched=[pid for pid in overview_points if points[pid].get('value_quality')=='exact' and numeric_span_matches(points[pid],m[0])]
        if len(matched)>1:
            from .source_check import fact_key
            if len({fact_key(points[pid]) for pid in matched})==1:
                matched=[next((pid for pid in matched if pid in annotations),matched[0])]
        return data_link(matched[0],points[matched[0]],m[0],annotations) if len(matched)==1 else m[0]
    overview=MEASUREMENT.sub(overview_number,candidate['overview'])
    home=f"# {title} · 研报精要\n\n研报观点：{overview}\n"
    from .report_identity import identity,label
    report_identity=identity(output)
    source_label=label(report_identity)
    error_text=error_summary(errors,points)
    if report_identity:error_text='\n'.join(line+' — '+source_label if line.startswith('- ') else line for line in error_text.split('\n'))
    home+=error_text
    if not candidate['claims']:
        home+='\n## 原文证据索引\n\n'+'\n'.join('- '+wiki('数据/'+p['id'],p['metric']+' · '+p['period']) for p in points.values() if p['record_status']=='active')+'\n'
    rendered_claims=[]
    for i,claim in enumerate(candidate["claims"]):
        cid=f"C{i+1:03}";aid=f"A{i+1:03}";link_map[cid]="结论/"+cid;link_map[aid]="论证/"+aid
        links,ids=refs(claim)
        record=dict(claim,id=cid,argument_id=aid,model_run_id=run["id"],data_point_ids=ids,review_status="pending")
        rendered_claims.append(record)
        attribution='研报判断' if claim['attribution']=='report_author_view' else '整理推断'
        statement=prose(claim['statement'],claim,cid,'statement')
        reasoning=prose(claim['reasoning'],claim,cid,'reasoning')
        home+="\n## "+claim["title"]+"\n\n"
        if report_identity:home+='相关研报：'+source_label+'\n\n'
        home+=statement+'\n\n'
        if reasoning and reasoning!=statement:home+=reasoning+'\n\n'
        # Figures and original tables are supporting evidence, below the argument.
        figure_ids=list(dict.fromkeys(claim.get('figure_ids',[])+[points[p].get('figure_id') for p in ids if points[p].get('figure_id')]))
        table_ids=list(dict.fromkeys(t for p in ids for t in matching_table_ids(points[p],cards)))
        for fid in figure_ids:
            item=summaries.get(fid) or saved_summaries.get(fid) or {}
            card=cards[fid]
            home+='- '+wiki('卡片/原图/'+fid,item.get('title') or card.get('interpreted_title') or card['title'])+('：'+item['summary'] if item.get('summary') else '')+'\n'
            home+='\n!'+wiki('附件/原图/'+fid+'.'+card['image_path'].rsplit('.',1)[1])+'\n\n'
            affected=[pid for pid in annotations if points[pid].get('figure_id')==fid]
            if affected:home+='\n图中错误数据：'+' · '.join(data_link(pid,points[pid],annotations=annotations) for pid in affected)+'\n'
        home+=table_links(table_ids,cards)
        home+=filing_links(output,ids,points)
        home+='\n'+source_links.links(claim['source_anchors'])+'\n'
        for pid in ([] if '{{D' in claim['statement']+claim['reasoning'] else ids):
            dp=points[pid]
            if dp.get('figure_id'):continue
            item=point_summaries.get(pid,{})
            sentence=item.get('summary') or saved_points.get(pid,{}).get('explanation','')
            from .claim_evidence import number_label
            home+='- '+(item.get('title') or dp['metric'])+'：'+data_link(pid,dp,annotations=annotations)+('；'+sentence if sentence else '')+'\n'
        home+="\n"+wiki("结论/"+cid,"证据与限制")+"\n"
        origin='相关研报：'+source_label+'\n\n'
        detail=f"# {cid} {claim['title']}\n\n"+origin+f"{statement}\n\n{reasoning}\n\n{attribution}。\n\n{links}\n\n"+wiki("论证/"+aid,"查看推理")+"\n"
        if claim["missing_evidence"]:detail+="\n关键不足："+"；".join(claim["missing_evidence"])+"\n"
        write_text(vault / f"结论/{cid}.md",detail)
        argument=f"# {aid} 论证\n\n"+origin+f"{reasoning}\n\n{links}\n\n"
        for key,label in (("assumptions","必要假设"),("counter_evidence","反证/替代解释"),("validation_signals","未来检验"),("missing_evidence","缺失证据")):
            if claim[key]:argument+=label+"："+"；".join(claim[key])+"\n\n"
        for check in candidate["financial_checks"]:
            if check["claim_index"]==i:
                check_links,_=refs(check)
                argument+=f"财务检查：{check['question']} · `{check['status']}`\n\n{check['reason']}\n\n{check_links}\n\n缺少："+"；".join(check["missing_evidence"])+"\n\n"
        write_text(vault / f"论证/{aid}.md",argument)
    if candidate["unresolved"]:
        import re
        concise=candidate['unresolved'][:3]
        if concise:home+="\n## 关键不确定性\n\n"+"\n".join("- "+x for x in concise)+"\n"
    home+="\n"+wiki("研究方法/本研报的方法卡","研究方法")+" · "+wiki("来源/处理限制","来源与处理限制")+" · "+wiki("来源/核查范围","核查范围")+"\n"
    write_text(vault / "首页.md",home)
    write_json(output/'20-extraction/unbound-numbers.json',unresolved_numbers)
    write_json(vault/'_meta/unbound-numbers.json',unresolved_numbers)
    method_page="# 本研报的方法\n"
    for method in candidate["research_methods"]:
        method_page+="\n## "+method["question"]+"\n\n指标："+"、".join(method["metrics"])+"。"+method["why"]+"\n\n基准："+method["benchmark"]+"\n\n用途："+method["story_role"]+"\n\n"
        method_page+=" · ".join(wiki("结论/"+f"C{i+1:03}",candidate['claims'][i]['title']) for i in dict.fromkeys(method["claim_indices"]))+"\n"
    write_text(vault / "研究方法/本研报的方法卡.md",method_page)
    write_text(vault / "来源/处理限制.md","# 来源与处理限制\n\n当前来源为研报；外部原始来源状态见各数据来源页。\n\n"+"\n".join("- "+x for x in candidate["unresolved"])+"\n")
    evidence={"model_run_id":run["id"],"fact_data_point_ids":point_ids,"claims":rendered_claims,"financial_checks":candidate["financial_checks"],"research_methods":candidate["research_methods"],"chart_requests":candidate["chart_requests"],"unresolved":candidate["unresolved"]}
    write_json(output / "20-extraction/narrative.json",rendered_claims)
    write_json(output / "20-extraction/financial-validation.json",candidate["financial_checks"])
    write_json(output / "20-extraction/research-method.json",candidate["research_methods"])
    write_json(output / "20-extraction/chart-requests.json",candidate["chart_requests"])
    cards=[read_json(p) for p in (output / '20-extraction/cards').glob('*.json')]
    active=[p for p in points.values() if p['record_status']=='active']
    nodes=[{"id":c["id"],"kind":"claim","record":c} for c in rendered_claims]
    nodes += [{"id":c["argument_id"],"kind":"argument","claim_id":c['id']} for c in rendered_claims]
    nodes += [{"id":d['id'],"kind":"data_point","record":d} for d in active]
    nodes += [{"id":c['id'],"kind":"figure" if c['id'].startswith('F') else 'table'} for c in cards]
    edges=[{"from":c["id"],"to":pid,"relation":"candidate_support"} for c in rendered_claims for pid in c["data_point_ids"]]
    edges += [{"from":c['id'],"to":c['argument_id'],"relation":"argument"} for c in rendered_claims]
    edges += [{"from":d['id'],"to":ref,"relation":"report_evidence"} for d in active for ref in (([d['figure_id']] if d.get('figure_id') else [])+d.get('table_ids',[]))]
    write_json(output / '30-graph/nodes.json',nodes)
    write_json(output / '30-graph/edges.json',edges)
    write_json(vault / '_meta/graph.json',{'nodes':nodes,'edges':edges})
    for path in (output / "20-extraction/report-runs").glob("*.json"):
        write_json(vault / ("_meta/report-runs/"+path.name),read_json(path))
    provenance={"content_origin":"qwen_api","layout_origin":"deterministic_python_renderer","runtime_requires_codex":False,
                "renderer_version":"0.10-whole-report",
                "model":run["model"],"report_context_run_id":context["id"],"report_analysis_run_id":run["id"],
                "methods":run["methods"],"prompt_version":run["prompt_version"],"raw_response_sha256":run["output_sha256"],
                "home_sha256":digest(home.encode()),"status":"review_required"}
    write_json(vault / "_meta/generation-receipt.json",provenance)
    # A local browser entry, useful even when Obsidian is not installed. Markdown remains the linked evidence view.
    body=[]
    for line in home.splitlines():
        if line.startswith("# "):body.append("<h1>"+html.escape(line[2:])+"</h1>")
        elif line.startswith("## "):body.append("<h2>"+html.escape(line[3:])+"</h2>")
        elif line.strip():
            def replace(match):
                path,label=match.group(1).split("|",1) if "|" in match.group(1) else (match.group(1),match.group(1))
                return '<a href="'+html.escape(path.split("#")[0]+".md",quote=True)+'">'+html.escape(label)+'</a>'
            import re
            escaped=html.escape(line)
            body.append("<p>"+re.sub(r"\[\[([^\]]+)\]\]",replace,escaped)+"</p>")
    write_text(vault / "精要.html","<!doctype html><html lang='zh-CN'><meta charset='utf-8'><title>研报精要</title><style>body{max-width:850px;margin:40px auto;padding:0 24px;font:17px/1.8 system-ui;color:#25343d}a{color:#237b92}h2{margin-top:32px}p{margin:10px 0}</style>"+"\n".join(body)+"</html>")
    return evidence
