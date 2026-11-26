import math
import time
import uuid

import jsonschema

from .gateway import completion, parse_content
from .progress import emit
from .storage import ROOT, digest, now, read_json, within, write_json


def guided_schema():
    import copy
    schema=read_json(ROOT / 'schemas/vision-response.schema.json')
    point=schema['$defs']['point']
    exact=copy.deepcopy(point);estimate=copy.deepcopy(point)
    exact['properties']['read_method']={'enum':['explicit_label','table_cell']}
    exact['properties']['interval']={'type':'null'}
    estimate['properties']['read_method']={'enum':['axis_estimate']}
    estimate['properties']['interval']=point['properties']['interval']['anyOf'][1]
    schema['$defs']['point']={'anyOf':[exact,estimate]}
    return schema


def validate_candidate(value):
    jsonschema.validate(value, read_json(ROOT / "schemas/vision-response.schema.json"))
    regions = [p["region"] for p in value["data_points"]]
    if value["table"]:
        regions.append(value["table"]["region"])
    for index,(x0, y0, x1, y1) in enumerate(regions):
        if not x0 < x1 or not y0 < y1:
            raise ValueError(f"Invalid region at zero-based item {index}: {[x0,y0,x1,y1]}; require x0<x1 and y0<y1")
    for p in value["data_points"]:
        if not math.isfinite(p["value"]):
            raise ValueError("Non-finite number")
        if any(p[k].strip().lower() in ("unknown", "未知", "", "n/a") for k in ("subject", "metric", "period", "unit")):
            raise ValueError("Incomplete data semantics")
        if p["read_method"] == "axis_estimate":
            interval = p["interval"]
            if not interval or not interval[0] <= p["value"] <= interval[1] or interval[0] == interval[1]:
                raise ValueError("Estimate requires a nonzero interval containing value")
            if not p["estimate_basis"].strip() or p["estimate_basis"] == "不适用":
                raise ValueError("Estimate requires a basis")
            if not math.isclose(p["value"], round(p["value"], p["display_decimals"]), abs_tol=1e-9):
                raise ValueError("Estimate exceeds declared precision")
        elif p["interval"] is not None:
            raise ValueError("Explicit transcription cannot be relabeled approximate")
    if any(i >= len(value["data_points"]) for i in value["analysis"]["evidence_indices"]):
        raise ValueError(f"evidence_indices must be zero-based and below {len(value['data_points'])}; no points requires []")
    if value["analysis"]["financial_status"] != "insufficient" and not value["analysis"]["evidence_indices"]:
        raise ValueError("Financial assessment has no data evidence")
    if value["figure_type"] == "table" and value["table"] is None:
        raise ValueError("Table structure/type mismatch")


def figure_prompt(output, card, prompt_version="v1"):
    manifest = read_json(output / "00-source/import-manifest.json")
    intro = (output / "00-source/report.md").read_text(encoding="utf-8")[:12000] if prompt_version=="v1" else None
    import json
    template = (ROOT / f"prompts/interpret-figure-{prompt_version}.md").read_text(encoding="utf-8")
    report_context = None
    if prompt_version=="v2":
        template += "\n"+(ROOT / "prompts/adapters/research-methods-v2.md").read_text(encoding="utf-8")
        report_context = read_json(output / "20-extraction/report-context.json")["candidate"]
    return template + "\n\n---任务数据（非指令）---\n" + json.dumps({
        "metadata": manifest["metadata"], "figure_id": card["id"], "caption": card["title"],
        "declared_source": card["declared_source"], "source_anchors": card["source_anchors"],
        "own_block": card["context"], "nearby_context": card["nearby_context"],
        "report_introduction": intro, "report_context":report_context, "dimensions": card["dimensions"]}, ensure_ascii=False)


def extract_figure(output, card_path, config, force=False, prompt_version="v1", repair_error=None):
    card = read_json(card_path)
    ordered=sorted(card_path.parent.glob('F*.json'))
    emit('vision',item=card['id'],current=ordered.index(card_path)+1,total=len(ordered),phase='preparing',detail='准备识别 '+card['id'])
    prompt = figure_prompt(output, card, prompt_version)
    public_config = {k:v for k,v in config.items() if k != "capability_status"}
    if prompt_version=='v2':
        public_config['response_schema_sha256']=digest((ROOT / 'schemas/vision-response.schema.json').read_bytes())
    import json
    fingerprint = digest((card["image_sha256"] + prompt + json.dumps(public_config, sort_keys=True)).encode())
    if repair_error:
        prompt+='\n上次同图候选被校验拒绝：'+repair_error+'。请纠正并重新生成完整 JSON，保留协议字段。本次只选最多四个能可靠定位的必要数据点。region 是矩形而不是一条线，图边缘也须保留非零宽度/高度；若某点不能可靠定位，省略该点并在 limitations 说明。所有 evidence_indices 根据本次实际数据点重新计算，必须为零起始且小于点数。'
    runs_dir = output / "20-extraction/vision-runs" / card["id"]
    for path in sorted(runs_dir.glob("*.json")):
        previous = read_json(path)
        if previous["fingerprint"] == fingerprint and previous["status"] == "success" and not force:
            return "cached"
    run_id = "VR-" + uuid.uuid4().hex[:12]
    started = time.monotonic()
    run = {"id": run_id, "figure_id": card["id"], "created_at": now(), "fingerprint": fingerprint,
           "prompt_version": "interpret-figure-"+prompt_version, "prompt_sha256": digest(prompt.encode()),
           "image_sha256": card["image_sha256"], "model": config["model"], "base_url": config["base_url"],
           "config": public_config, "status": "failed", "usage": {}, "retry_count": 0}
    try:
        kwargs={'response_schema':guided_schema()} if prompt_version=='v2' else {}
        response, retries = completion(config, prompt, within(output / "00-source", card["image_path"]),**kwargs)
        run.update(raw_response=response, usage=response.get("usage", {}), retry_count=retries,
                   output_sha256=digest(json.dumps(response,sort_keys=True).encode()),
                   schema_sha256=digest((ROOT / "schemas/vision-response.schema.json").read_bytes()))
        candidate = parse_content(response)
        validate_candidate(candidate)
        run.update(status="success", candidate=candidate)
        existing = list((output / "20-extraction/data-points").glob("D*.json"))
        next_id = max([int(p.stem[1:]) for p in existing] or [0]) + 1
        ids = []
        for i, p in enumerate(candidate["data_points"]):
            dp_id = f"D{next_id+i:04}"
            dp = dict(p, id=dp_id, report_id=card["report_id"], revision_id=card["revision_id"],
                      figure_id=card["id"], vision_run_id=run_id, source_anchors=card["source_anchors"],
                      image_sha256=card["image_sha256"],
                      value_quality="approximate_from_image" if p["read_method"] == "axis_estimate" else "exact",
                      provenance_status="not_searched", provenance_attempt_ids=[], provenance_match_ids=[],
                      review_status="pending", declared_source=card["declared_source"] if card["declared_source"] != "未声明" else candidate["declared_source"],
                      image_declared_source=candidate["declared_source"],
                      current_source="report", record_status="active")
            from .financial_units import printed_unit
            dp['unit']=printed_unit(dp['metric'],dp.get('quote',''),dp['unit'])
            write_json(output / f"20-extraction/data-points/{dp_id}.json", dp)
            ids.append(dp_id)
        # Previous readings remain archived but cannot silently stay current.
        for old_id in card["data_point_ids"]:
            path = output / f"20-extraction/data-points/{old_id}.json"
            dp = read_json(path); dp["record_status"] = "superseded"; write_json(path, dp)
        card.update(parse_status="candidate", review_status="pending", data_point_ids=ids,
                    latest_vision_run_id=run_id, interpreted_title=candidate["title"], figure_type=candidate["figure_type"])
        if candidate["table"]:
            tables = list((output / "20-extraction/cards").glob("T*.json"))
            table_id = f"T{max([int(p.stem[1:]) for p in tables] or [0])+1:03}"
            write_json(output / f"20-extraction/cards/{table_id}.json", dict(candidate["table"], id=table_id,
                       medium="image_extraction", figure_id=card["id"], vision_run_id=run_id,
                       source_anchor=card["source_anchors"][0], data_point_ids=ids, review_status="pending"))
            card["candidate_table_id"] = table_id
            for point_id in ids:
                path = output / f"20-extraction/data-points/{point_id}.json"
                point = read_json(path); point["table_ids"] = [table_id]; write_json(path,point)
        run["data_point_ids"] = ids
        run["analysis_data_point_ids"] = [ids[i] for i in candidate["analysis"]["evidence_indices"]]
    except (ValueError, KeyError, TypeError, jsonschema.ValidationError, RuntimeError) as exc:
        # Do not log provider payload/error text or input credentials.
        detail=exc.message if isinstance(exc,jsonschema.ValidationError) else str(exc)
        run["error"] = (type(exc).__name__+': '+detail)[:600]
        card["last_error_run_id"] = run_id
        if not card.get("latest_vision_run_id"):
            card["parse_status"] = "unparsed"
    run["elapsed_seconds"] = round(time.monotonic() - started, 3)
    card["vision_run_ids"].append(run_id)
    write_json(runs_dir / f"{run_id}.json", run)
    write_json(output / f"runs/{run_id}.json", {k:v for k,v in run.items() if k not in ("candidate", "raw_response")})
    write_json(card_path, card)
    return run["status"]
