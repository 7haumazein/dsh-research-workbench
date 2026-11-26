"""Separate search adapter. Search hits are never verification."""
import json
import os
import urllib.parse
import urllib.request
import uuid

from .storage import now, read_json, write_json


def search_pending(output):
    key = os.environ.get("CUFELO_BRAVE_API_KEY", "")
    counts = {"searched": 0, "unavailable": 0, "failed": 0}
    for path in sorted((output / "20-extraction/data-points").glob("D*.json")):
        dp = read_json(path)
        if dp["record_status"] != "active" or dp["provenance_status"] != "not_searched":
            continue
        hint = read_json(output / f"20-extraction/cards/{dp['figure_id']}.json")["declared_source"] if dp.get("figure_id") else dp["declared_source"]
        query = (" ".join(dp[k] for k in ("subject", "metric", "period", "unit"))+" "+hint)[:450]
        attempt_id = "PA-" + uuid.uuid4().hex[:12]
        attempt = {"id": attempt_id, "data_point_id": dp["id"], "created_at": now(), "query": query,
                   "adapter": "brave", "status": "unavailable", "candidates": [], "accessed_sources": [],
                   "reason": "Search adapter credential not configured; no external search performed"}
        if key:
            try:
                req = urllib.request.Request("https://api.search.brave.com/res/v1/web/search?" + urllib.parse.urlencode({"q":query,"count":5}),
                      headers={"Accept":"application/json", "X-Subscription-Token":key})
                # Search endpoint is fixed; refuse redirect forwarding.
                from .gateway import APIError
                class NoRedirect(urllib.request.HTTPRedirectHandler):
                    def redirect_request(self, *args):
                        return None
                with urllib.request.build_opener(NoRedirect).open(req, timeout=20) as response:
                    result = json.load(response)
                if key in json.dumps(result):
                    raise APIError("Credential echo discarded")
                attempt.update(status="searched", reason="Candidate search only; original pages not verified",
                               candidates=[{"title":r.get("title"),"url":r.get("url"),"description":r.get("description")}
                                           for r in result.get("web",{}).get("results",[])])
                dp["provenance_status"] = "candidate_original" if attempt["candidates"] else "report_only"
            except Exception:
                attempt.update(status="failed", reason="Search API failed; error body withheld")
        # Do not pile up identical disabled-adapter records on resume.
        if not key and dp["provenance_attempt_ids"]:
            counts["unavailable"] += 1
            continue
        dp["provenance_attempt_ids"].append(attempt_id)
        write_json(output / f"20-extraction/provenance/{attempt_id}.json", attempt)
        write_json(path, dp)
        counts[attempt["status"]] += 1
    return counts
