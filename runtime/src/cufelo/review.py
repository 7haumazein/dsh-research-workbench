import uuid

from .storage import digest, now, read_json, safe_name, write_json


def review_point(output, point_id, decision, reviewer, reason):
    safe_name(point_id)
    if not reviewer.strip() or not reason.strip():
        raise ValueError("Review requires a reviewer and reason")
    path = output / f"20-extraction/data-points/{point_id}.json"
    dp = read_json(path)
    if dp["record_status"] != "active":
        raise ValueError("Cannot approve a superseded reading")
    if decision == "approved" and dp.get("quality_flags"):
        raise ValueError("Resolve semantic flags through a corrected candidate before approval")
    record = {"id":"RV-"+uuid.uuid4().hex[:12],"point_id":point_id,"created_at":now(),
              "reviewer":reviewer,"reason":reason,"decision":decision,"previous_record_sha256":digest(path.read_bytes()),
              "value":dp["value"],"region":dp["region"],"vision_run_id":dp["vision_run_id"],
              "analysis_run_id":dp.get('analysis_run_id'),"source_kind":dp.get('source_kind','image')}
    write_json(output / f"50-review/records/{record['id']}.json", record)
    dp["review_status"] = decision
    dp.setdefault("review_record_ids",[]).append(record["id"])
    write_json(path, dp)
    # Any existing chart may depend on a changed record; mark for regeneration.
    for chart in (output / "40-obsidian/图表").glob("*/chart-spec.json"):
        spec = read_json(chart)
        if point_id in spec["data_point_ids"]:
            spec["validation_status"] = "review_required"
            write_json(chart, spec)
    return record["id"]
