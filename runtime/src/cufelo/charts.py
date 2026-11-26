"""Only reviewed, admissible evidence can enter generated chart artifacts."""
import csv
import io

from .storage import ROOT, digest, now, read_json, safe_name, within, write_json, write_text


def admission(dp, output):
    if dp.get("quality_flags"):
        return False, "Unresolved semantic quality flags"
    if dp["content_type"] == "unknown":
        return False, "Actual/forecast basis is unresolved"
    if dp["record_status"] != "active" or dp["review_status"] != "approved" or not dp.get("review_record_ids"):
        return False, "Reading is unreviewed, rejected, or superseded"
    if dp["provenance_status"] in ("not_searched","candidate_original","conflict"):
        return False, "Source search/verification incomplete or conflicting"
    if dp["value_quality"] == "approximate_from_image":
        attempts = [read_json(output / f"20-extraction/provenance/{a}.json") for a in dp["provenance_attempt_ids"]]
        if not any(a["status"] == "searched" for a in attempts):
            return False, "No actual search attempt; disabled adapter does not qualify"
        if not dp["interval"] or not dp["estimate_basis"]:
            return False, "Approximation lacks interval/basis"
        return True, "Reviewed approximation"
    if dp["provenance_status"] == "verified_original" and dp["provenance_match_ids"]:
        # A future verifier must supply these records; no model can set this status.
        for match_id in dp["provenance_match_ids"]:
            match = read_json(output / f"20-extraction/provenance/{safe_name(match_id)}.json")
            checks = match.get("field_matches",{})
            if match.get("data_point_id") == dp["id"] and match.get("result") == "verified_original" and all(
                checks.get(k) is True for k in ("subject","metric","period","unit","value","content_type","version")
            ) and match.get("source_record_id") and match.get("review_status") == "approved":
                source_path = output / f"20-extraction/sources/{safe_name(match['source_record_id'])}.json"
                if not source_path.is_file():
                    continue
                source = read_json(source_path)
                evidence = within(output / "20-extraction", source.get("evidence_file", "missing-evidence"))
                reading_fields = ("subject","metric","period","unit","value","content_type","image_sha256","vision_run_id")
                if (source.get("accessed_at") and source.get("version") == match.get("source_version")
                    and evidence.is_file() and digest(evidence.read_bytes()) == source.get("evidence_sha256")
                    and match.get("reading") == {k:dp[k] for k in reading_fields}):
                    return True, "Verified original with access evidence and bound reading"
    return False, "Exact report values require individual original-source matches"


def generate_chart(output, ids, title):
    if not ids or len(set(ids)) != len(ids):
        raise ValueError("Chart needs distinct data point IDs")
    points = [read_json(output / f"20-extraction/data-points/{safe_name(i)}.json") for i in ids]
    for dp in points:
        passed, reason = admission(dp, output)
        if not passed:
            raise ValueError(dp["id"]+": "+reason)
    if len({(p["subject"],p["metric"],p["unit"],p["content_type"]) for p in points}) != 1:
        raise ValueError("One chart must use comparable subject/metric/unit/actual-forecast basis")
    if len({p["period"] for p in points}) != len(points):
        raise ValueError("Duplicate periods cannot be plotted as distinct observations")
    charts = output / "40-obsidian/图表"
    n = max([int(p.name[2:]) for p in charts.glob("CH*") if p.name[2:].isdigit()] or [0])+1
    chart_id = f"CH{n:03}"
    target = charts / chart_id
    buf = io.StringIO(newline="")
    fields = ["id","period","value","unit","content_type","value_quality","provenance_status","display_decimals","lower","upper"]
    writer = csv.DictWriter(buf,fieldnames=fields); writer.writeheader()
    for dp in points:
        row = {k:dp[k] for k in fields if k in dp}
        row.update(lower=dp["interval"][0] if dp["interval"] else dp["value"], upper=dp["interval"][1] if dp["interval"] else dp["value"])
        writer.writerow(row)
    write_text(target / "data.csv",buf.getvalue())
    spec = {"id":chart_id,"question":title,"kind":"bar","data_point_ids":ids,"created_at":now(),
            "data_sha256":digest((target / "data.csv").read_bytes()),"validation_status":"approved",
            "point_record_sha256":{p["id"]:digest((output / f"20-extraction/data-points/{p['id']}.json").read_bytes()) for p in points},
            "code_method":"audited deterministic template v1; no arbitrary model code executed"}
    write_json(target / "chart-spec.json",spec)
    template = (ROOT / "src/cufelo/plot_template.py").read_text(encoding="utf-8")
    write_text(target / "code/plot.py",template)
    from .plot_template import plot
    plot(target)
    body = f"# {chart_id} {title}\n\n![[图表/{chart_id}/chart.svg]]\n\n" + "\n".join("- [[数据/"+p["id"]+"|"+p["id"]+"]]："+p["value_quality"]+" / "+p["provenance_status"] for p in points)
    body += f"\n\n[数据](data.csv) · [规格](chart-spec.json) · [[图表/{chart_id}/code/绘图代码|绘图代码]]\n"
    write_text(target / "卡片.md",body)
    write_text(target / "图表说明.md",body+"\n区间线表示估读区间；约值在数值标签与图例区分。数据来自明确 ID，未执行模型生成任意代码。\n")
    write_text(target / "code/绘图代码.md", "# 绘图代码\n\n```python\n"+template+"\n```\n\n[实际代码](plot.py)\n")
    write_json(output / f"runs/{chart_id}.json",dict(spec,stage="chart",code_sha256=digest(template.encode()),status="success"))
    return chart_id
