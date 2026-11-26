"""Conservative semantic checks on candidate snapshots, with append-only receipts."""
import re
import uuid

from .storage import digest, now, read_json, write_json


def check_candidate_semantics(output):
    manifest = read_json(output / "00-source/import-manifest.json")
    date = str(manifest["metadata"].get("published_at", ""))
    year = int(date[:4]) if re.match(r"^\d{4}",date) else None
    for path in (output / "20-extraction/data-points").glob("D*.json"):
        dp = read_json(path)
        if dp["record_status"] != "active":
            continue
        before = dict(dp)
        metric = dp["metric"].lower()
        # The fact that a target was published does not make the target an actual realized price.
        if any(term in metric for term in ("目标价", "target price", "price target")) and dp["content_type"] != "report_author_estimate":
            dp["model_content_type"] = dp["content_type"]
            dp["content_type"] = "report_author_estimate"
            dp["semantic_normalization_reason"] = "Published price targets are author estimates, not realized prices"
            dp["review_status"] = "pending"
        period_years = [int(x) for x in re.findall(r"\b(?:19|20)\d{2}\b",dp["period"])]
        if year and period_years and max(period_years)>year and dp["content_type"] == "actual":
            flags = set(dp.get("quality_flags",[])); flags.add("future_period_classified_actual")
            dp["quality_flags"] = sorted(flags)
            dp["review_status"] = "pending"
        if dp != before:
            receipt_id = "SQ-" + uuid.uuid4().hex[:12]
            write_json(output / f"50-review/records/{receipt_id}.json",{
                "id":receipt_id,"created_at":now(),"record_type":"semantic_candidate_check",
                "point_id":dp["id"],"operator":"deterministic_quality_rules_v1",
                "previous_record_sha256":digest(path.read_bytes()),"before":before,"after":dp,
                "note":"No numerical value changed; no human or original-source approval granted"})
            dp.setdefault("semantic_check_record_ids",[]).append(receipt_id)
            write_json(path,dp)
