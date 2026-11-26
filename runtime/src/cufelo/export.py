import re
import shutil
import html

from .storage import digest, now, read_json, write_json, write_text


def wiki(path, label=None):
    return "[[" + path + ("|" + label.replace("|", " ").replace("]", "") if label else "") + "]]"


def render(output):
    from .source_links import SourceLinks
    source_links=SourceLinks(output)
    from .quality import check_candidate_semantics
    check_candidate_semantics(output)
    vault = output / "40-obsidian"
    manifest = read_json(output / "00-source/import-manifest.json")
    report_id, revision = manifest["report_id"], manifest["revision_id"]
    link_map = {}
    points = [read_json(p) for p in sorted((output / "20-extraction/data-points").glob("D*.json"))]
    cards = [read_json(p) for p in sorted((output / "20-extraction/cards").glob("*.json"))]
    figures = [c for c in cards if c["id"].startswith("F")]
    source_text = (output / "10-normalized/report-with-anchors.md").read_text(encoding="utf-8")
    # Preserve upstream text/anchors, disable original relative links that point outside delivered snapshot.
    # Figures link to copied attachments; other local links remain readable as literal paths.
    for f in figures:
        target = vault / "附件/原图" / (f["id"] + "." + f["image_path"].rsplit(".",1)[1])
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(output / "00-source" / f["image_path"], target)
        source_text = source_text.replace(f"![]({f['image_path']})", "!" + wiki(target.relative_to(vault).as_posix()))
    source_text = re.sub(r"(?<!!)\[([^\]]+)\]\((?!https?://)([^)]+)\)", r"\1（上游路径：`\2`；完整输入见 reports）", source_text)
    write_text(vault / "原文/研报原文.md", source_text)
    methods, financial, analysis_records = [], [], []
    for f in figures:
        page = f"卡片/原图/{f['id']}"
        link_map[f["id"]] = page
        attachment = f"附件/原图/{f['id']}." + f["image_path"].rsplit(".",1)[1]
        body = f"# {f['id']} {f.get('interpreted_title', f['title'])}\n\n!{wiki(attachment)}\n\n"
        body += f"解析状态：`{f['parse_status']}`；人工复核：`{f['review_status']}`。当前来源为研报。\n\n研报声明来源：{f['declared_source']}\n\n"
        body += "原文：" + source_links.links(f['source_anchors']) + "\n\n"
        if f.get("latest_vision_run_id"):
            run = read_json(output / f"20-extraction/vision-runs/{f['id']}/{f['latest_vision_run_id']}.json")
            c = run["candidate"]
            body += "图中坐标/图例：" + "; ".join(c["axes"] + c["legends"]) + "\n\n限制：" + "; ".join(c["limitations"]) + "\n\n"
            analysis = dict(c["analysis"], figure_id=f["id"], vision_run_id=run["id"], data_point_ids=run["analysis_data_point_ids"], review_status="pending")
            analysis_records.append(analysis)
            body += "候选解读（待复核）：" + analysis["claim"] + "\n\n归属：`" + analysis["attribution"] + "`\n\n推理：" + analysis["reasoning"] + "\n\n"
            body += "假设：" + "; ".join(analysis["assumptions"]) + "\n\n反证：" + "; ".join(analysis["counter_evidence"]) + "\n\n未来验证：" + "; ".join(analysis["validation_signals"]) + "\n\n"
            body += "缺失证据：" + "; ".join(analysis["missing_evidence"]) + "\n\n"
            methods.append({"figure_id":f["id"],"vision_run_id":run["id"],"data_point_ids":analysis["data_point_ids"],
                            "method":analysis["research_method"],"review_status":"pending"})
            financial.append({"figure_id":f["id"],"status":analysis["financial_status"],"data_point_ids":analysis["data_point_ids"],"missing_evidence":analysis["missing_evidence"],"review_status":"pending"})
        body += "候选数据：\n\n" + "\n".join("- " + wiki("数据/" + d,d) for d in f["data_point_ids"]) + "\n"
        write_text(vault / (page + ".md"), body)
    for t in [c for c in cards if c["id"].startswith("T")]:
        page = "卡片/原表/"+t["id"]; link_map[t["id"]] = page
        rows = t["rows"]
        body = '# 研报原表\n\n'
        if t["medium"] == "image_extraction":
            body += '表格由研报图片转录，可对照'+wiki("卡片/原图/"+t["figure_id"],"原图")+'。\n\n'
        else:
            body += source_links.links([t['source_anchor']]) + "\n\n"
        body += '<table>'+''.join('<tr>'+''.join('<td>'+html.escape(str(cell))+'</td>' for cell in row)+'</tr>' for row in rows)+'</table>\n'
        write_text(vault / (page+".md"), body)
    for dp in points:
        page = "数据/"+dp["id"]; link_map[dp["id"]] = page
        source_page = "来源/"+dp["id"]
        decimals = dp["display_decimals"]
        shown = f"{dp['value']:.{decimals}f}" if dp["value_quality"] == "approximate_from_image" else str(dp["value"])
        body = f"# {dp['id']} {dp['metric']}\n\n候选数值：{'约 ' if dp['value_quality']=='approximate_from_image' else ''}{shown} {dp['unit']}\n\n"
        body += "\n".join(f"- {k}：{dp[k]}" for k in ("subject","period","content_type","value_quality","review_status","provenance_status","record_status","read_method","region","quote","interval","estimate_basis"))
        if dp.get("quality_flags") or dp.get("semantic_normalization_reason"):
            body += "\n\n语义检查：" + "; ".join(dp.get("quality_flags",[])) + " " + dp.get("semantic_normalization_reason","")
        body += "\n\n" + (wiki("卡片/原图/"+dp["figure_id"],"原图/区域")+" · " if dp.get("figure_id") else "") + wiki(source_page,"查源记录") + "\n\n"
        if dp.get("table_ids"):
            body += " · ".join(wiki("卡片/原表/"+t,"原表单元格") for t in dp["table_ids"]) + "\n\n"
        body += source_links.links(dp['source_anchors'])
        write_text(vault / (page+".md"),body)
        attempts = [read_json(output / f"20-extraction/provenance/{a}.json") for a in dp["provenance_attempt_ids"]]
        figure = next((f for f in figures if f["id"]==dp.get("figure_id")),None)
        report_hint = figure["declared_source"] if figure else dp["declared_source"]
        image_hint = dp.get("image_declared_source",dp["declared_source"])
        write_text(vault / (source_page+".md"),f"# {dp['id']} 来源状态\n\n当前来源为研报。研报图注声明来源：{report_hint}\n\n模型识别的图内来源文字（候选）：{image_hint}\n\n原始来源状态：`{dp['provenance_status']}`。搜索候选不等于核验结果。\n\n```json\n" + __import__("json").dumps(attempts,ensure_ascii=False,indent=2) + "\n```\n")
    generated = []
    for spec_path in sorted((vault / "图表").glob("*/chart-spec.json")):
        spec = read_json(spec_path)
        for point_id, expected in spec["point_record_sha256"].items():
            p = output / f"20-extraction/data-points/{point_id}.json"
            if not p.is_file() or digest(p.read_bytes()) != expected or read_json(p)["record_status"] != "active":
                spec["validation_status"] = "review_required"
        write_json(spec_path,spec)
        generated.append(spec)
        link_map[spec["id"]] = "图表/"+spec["id"]+"/卡片"
    home = f"# {report_id} · 研报证据\n\n"+wiki('原文/研报原文','查看研报原文')+'\n\n'
    home += '\n'.join('- '+wiki('数据/'+d['id'],d['metric']+' · '+d['period']) for d in points if d['record_status']=='active')+'\n\n'
    home += "\n".join("- " + wiki(link_map[f["id"]],f["id"]+" "+f.get("interpreted_title",f["title"])) + "：`"+f["parse_status"]+"`" for f in figures)
    home += "\n\n" + wiki("研究方法/本研报的方法卡","候选研究方法") + "\n"
    if generated:
        home += "\n生成图档案：\n\n" + "\n".join("- "+wiki(link_map[s["id"]],s["id"])+"；校验状态：`"+s["validation_status"]+"`" for s in generated) + "\n"
    write_text(vault / "首页.md",home)
    write_text(vault / "研究方法/本研报的方法卡.md", "# 本研报的方法卡（图像部分候选）\n\n所有解读待复核；缺少正文全量论证分析。\n\n" + "\n\n".join(wiki("卡片/原图/"+m["figure_id"],m["figure_id"])+"："+m["method"] for m in methods))
    evidence = {"report_id":report_id,"revision_id":revision,"cards":cards,"data_points":points,"analysis":analysis_records,"financial_validation":financial,"research_method":methods,"generated_charts":generated}
    write_json(output / "20-extraction/narrative.json",analysis_records)
    write_json(output / "20-extraction/research-method.json",methods)
    write_json(output / "20-extraction/financial-validation.json",financial)
    if (output / "20-extraction/report-analysis.json").exists():
        from .report_render import render_report
        report_evidence=render_report(output,vault,link_map)
        evidence["report_analysis"]=report_evidence
    write_json(vault / "_meta/evidence.json", evidence)
    write_json(vault / "_meta/provenance.json", [read_json(p) for p in (output / "20-extraction/provenance").glob("*.json")])
    write_json(vault / "_meta/source-matches.json", [read_json(p) for p in (output / "20-extraction/source-matches").glob("*.json")])
    if (output/'runs/source-check-latest.json').exists():
        write_json(vault/'_meta/source-check.json',read_json(output/'runs/source-check-latest.json'))
    for run_id in {p.get('source_check',{}).get('run_id') for p in points} - {None}:
        path=output/f'runs/source-check/{run_id}.json'
        if path.exists():write_json(vault/f'_meta/source-check-runs/{run_id}.json',read_json(path))
    for p in (output / "20-extraction/sources").glob("*.json"):
        doc=read_json(p)
        write_json(vault / ('_meta/sources/'+p.name),{k:v for k,v in doc.items() if k!='raw_path'})
    for point in points:
        match=point.get('source_check',{})
        if not match.get('quote') or not match.get('source_id'):continue
        doc=read_json(output / f"20-extraction/sources/{match['source_id']}.json")
        excerpt='# '+point['metric']+' · 原始材料证据\n\n发布者：'+doc['publisher']+'；读取时间：'+doc['accessed_at']+'。\n\n'
        excerpt+='[打开原始发布材料]('+doc['url'].replace(')','%29')+')\n\n'
        excerpt+='本项对应原文：\n\n> '+match['quote'].replace('\n','\n> ')+'\n\n'
        if doc['media']=='pdf':
            from .source_documents import raw_document_path
            raw=raw_document_path(doc)
            target=vault / ('附件/来源/'+doc['id']+'.pdf')
            target.parent.mkdir(parents=True,exist_ok=True)
            if raw.is_file():
                shutil.copy2(raw,target)
                excerpt+=wiki(target.relative_to(vault).as_posix(),'已保存的原始PDF')+'；PDF物理页码：'+str(match.get('page','未提供'))+'。\n\n'
        chunk=next((c for c in doc['chunks'] if c['id']==match['chunk_id']),None)
        if chunk:excerpt+='所在原文段落或表格：\n\n'+chunk['text']+'\n'
        write_text(vault / ('来源/证据/'+match['id']+'.md'),excerpt)
    write_json(vault / "_meta/link-map.json",link_map)
    # Offline handoff includes vision and review records as well as evidence.
    for f in figures:
        for run_id in f["vision_run_ids"]:
            path = output / f"20-extraction/vision-runs/{f['id']}/{run_id}.json"
            write_json(vault / f"_meta/vision-runs/{f['id']}/{run_id}.json",read_json(path))
    for p in (output / "50-review/records").glob("*.json"):
        write_json(vault / ("_meta/review-records/"+p.name),read_json(p))
    from .reader import reader_pages, browser_pages
    reader_pages(output,vault)
    from .source_coverage import write_coverage
    write_coverage(output,vault)
    from .selected_data import compact_vault
    compact_vault(output,vault)
    from .obsidian_view import build_graph
    build_graph(output,vault)
    options=output/'runs/library-options.json'
    if not (options.exists() and read_json(options).get('obsidian_only')):browser_pages(vault)
    if (vault/'_meta/generation-receipt.json').exists() and (output/'20-extraction/reader-explanations.json').exists():
        receipt=read_json(vault/'_meta/generation-receipt.json')
        reader=read_json(output/'20-extraction/reader-explanations.json')
        receipt.update(renderer_version='0.9',reader_model_run_ids=reader['model_run_ids'],reader_content_origin=reader['content_origin'],reader_generation_notice=reader.get('generation_notice'),home_sha256=digest((vault/'首页.md').read_bytes()))
        write_json(vault/'_meta/generation-receipt.json',receipt)
    errors = check_links(vault)
    write_json(output / "50-review/checks.json", {"created_at":now(),"link_errors":errors,
               "package_status":"review_required","figure_count":len(figures),"data_point_count":len(points),
               "unparsed_figures":[f["id"] for f in figures if f["parse_status"]=="unparsed"],
               "note":"Structural checks do not constitute visual or source verification"})
    files = {p.relative_to(vault).as_posix():digest(p.read_bytes()) for p in vault.rglob("*") if p.is_file() and p.name != "manifest.json"}
    write_json(vault / "_meta/manifest.json", {"schema_version":"0.8" if evidence.get('report_analysis') else "0.7","report_id":report_id,"revision_id":revision,
               "package_status":"review_required","created_at":now(),"files":files})
    return errors


def check_links(vault):
    errors = []
    for path in vault.rglob("*.md"):
        for link in re.findall(r"\[\[([^\]]+)\]\]",path.read_text(encoding="utf-8")):
            target = link.split("|",1)[0]
            filename, _, anchor = target.partition("#")
            dest = vault / filename
            if not dest.is_file():
                dest = vault / (filename+".md")
            if not dest.is_file() or (anchor.startswith("^") and anchor not in dest.read_text(encoding="utf-8")):
                errors.append({"page":path.relative_to(vault).as_posix(),"target":target})
    return errors
