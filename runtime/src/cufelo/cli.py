import argparse
import json
import sys
import uuid
from pathlib import Path

from .export import render
from .gateway import completion, parse_content
from .ingest import import_report
from .provenance import search_pending
from .storage import ROOT, now, read_json, write_json, project_path
from .vision import extract_figure


def probe(config):
    from PIL import Image, ImageDraw, ImageFont
    # Non-report image: verify that an API actually observes pixels rather than merely accepts image_url.
    nonce = str(int(uuid.uuid4().hex[:6],16))
    image = Image.new("RGB",(600,260),"white")
    draw = ImageDraw.Draw(image)
    draw.rectangle((20,20,280,150),fill="red"); draw.rectangle((320,20,580,150),fill="blue")
    try:font = ImageFont.truetype('arial.ttf',55)
    except OSError:font = ImageFont.load_default()
    draw.text((60,180),nonce,font=font,fill="black")
    path = ROOT / "workspace/cache/vision-probe.png"
    path.parent.mkdir(parents=True,exist_ok=True); image.save(path)
    receipt = {"stage":"vision_probe","created_at":now(),"model":config["model"],"base_url":config["base_url"],"status":"failed"}
    try:
        raw,retries = completion(config,'Observe the attached image. Return only JSON {"left_color":"...","right_color":"...","number":"..."}. Use English color names.',path)
        value = parse_content(raw)
        passed = value.get("left_color","").lower()=="red" and value.get("right_color","").lower()=="blue" and str(value.get("number"))==nonce
        receipt.update(status="success" if passed else "failed",observed=value,usage=raw.get("usage",{}),retry_count=retries,
                       reason="Pixel challenge passed" if passed else "Pixels were not correctly identified; do not enable batch")
    except Exception as exc:
        receipt["reason"] = str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__
    write_json(ROOT / ("workspace/cache/vision-probe-"+uuid.uuid4().hex[:8]+".json"),receipt)
    print(json.dumps(receipt,ensure_ascii=False))
    return 0 if receipt["status"]=="success" else 2


def main():
    parser = argparse.ArgumentParser(description="CUFEL-O figure evidence pipeline")
    sub = parser.add_subparsers(dest="command",required=True)
    p = sub.add_parser("probe"); p.add_argument("--config",type=Path,default=ROOT / "configs/model-active.json")
    p = sub.add_parser("pipeline",help="Qwen report context, vision v2, full synthesis and evidence export")
    p.add_argument("--reports",type=Path,default=ROOT / "reports")
    p.add_argument("--output",type=Path,default=ROOT / "workspace/artifacts")
    p.add_argument("--config",type=Path,default=ROOT / "configs/model-active.json")
    p.add_argument("--revision",default=None)
    p = sub.add_parser("run")
    p.add_argument("--reports",type=Path,default=ROOT / "reports")
    p.add_argument("--output",type=Path,default=ROOT / "workspace/artifacts")
    p.add_argument("--revision",default="r002-vision")
    p.add_argument("--config",type=Path,default=ROOT / "configs/model-active.json")
    p.add_argument("--offline",action="store_true",help="Register/export without any model call")
    p.add_argument("--limit",type=int,default=0,help="Maximum API calls in this invocation; 0 means all")
    p.add_argument("--force",action="store_true",help="Append a new vision candidate even when cached")
    p = sub.add_parser("render"); p.add_argument("package",type=Path)
    p = sub.add_parser("resume",help="Resume prepared draft without repeating report reading or vision")
    p.add_argument("package",type=Path)
    p.add_argument("--config",type=Path,default=ROOT / "configs/model-active.json")
    p = sub.add_parser("explain",help="Generate reader explanations with Qwen and export evidence pages")
    p.add_argument("package",type=Path)
    p.add_argument("--config",type=Path,default=ROOT / "configs/model-active.json")
    p = sub.add_parser("summarize-home",help="Generate only homepage figure meaning with Qwen")
    p.add_argument("package",type=Path)
    p.add_argument("--config",type=Path,default=ROOT / "configs/model-active.json")
    p = sub.add_parser("summarize-report",help="Read full report, extract facts and viewpoints, export; reuse vision")
    p.add_argument("package",type=Path)
    p.add_argument("--config",type=Path,default=ROOT / "configs/model-active.json")
    p = sub.add_parser('rebind-report',help='Apply current numeric binding to saved Qwen synthesis, then export')
    p.add_argument('package',type=Path)
    p.add_argument('--config',type=Path,default=ROOT/'configs/model-active.json')
    p = sub.add_parser('label-source-links',help='Generate source link names with Qwen, then export existing results')
    p.add_argument('package',type=Path)
    p.add_argument('--config',type=Path,default=ROOT/'configs/model-active.json')
    p = sub.add_parser("web",help="Local browser controls for the standalone Qwen pipeline")
    p.add_argument("--port",type=int,default=8765)
    p.add_argument("--config",type=Path,default=ROOT / "configs/model-active.json")
    p = sub.add_parser("search"); p.add_argument("package",type=Path)
    p = sub.add_parser("audit",help="Audit the whole report before summary; reuse saved vision and source materials")
    p.add_argument("package",type=Path)
    p.add_argument("--config",type=Path,default=ROOT / "configs/model-active.json")
    p = sub.add_parser("verify-sources",help="Verify priority data against original sources, then export; no vision rerun")
    p.add_argument("package",type=Path)
    p.add_argument("--config",type=Path,default=ROOT / "configs/model-active.json")
    p.add_argument("--settings",type=Path,default=ROOT / "configs/source-check.json")
    p.add_argument("--point-ids",nargs="+")
    p.add_argument("--force",action="store_true")
    p = sub.add_parser("review"); p.add_argument("package",type=Path); p.add_argument("point_id")
    p.add_argument("--decision",choices=["approved","rejected"],required=True)
    p.add_argument("--reviewer",required=True); p.add_argument("--reason",required=True)
    p = sub.add_parser("chart"); p.add_argument("package",type=Path); p.add_argument("point_ids",nargs="+"); p.add_argument("--title",required=True)
    args = parser.parse_args()
    for name in ('config','package','reports','output','settings'):
        if hasattr(args,name):setattr(args,name,project_path(getattr(args,name)))
    try:
        if args.command == "web":
            from .web import serve
            serve(args.port,args.config);return 0
        if args.command == "probe":
            return probe(read_json(args.config))
        if args.command == "pipeline":
            from .pipeline import process_reports
            return process_reports(args.reports,args.output,read_json(args.config),args.revision)
        if args.command == "run":
            if args.limit < 0:
                raise ValueError("Limit cannot be negative")
            config = read_json(args.config)
            sources = [args.reports] if (args.reports / "report.md").exists() else sorted(p.parent for p in args.reports.glob("*/report.md"))
            if not sources:
                raise ValueError("No report.md input found")
            failures, calls = 0, 0
            for source in sources:
                output = import_report(source,args.output,args.revision)
                result = {"package":str(output),"success":0,"failed":0,"cached":0,"skipped":0}
                if not args.offline:
                    for card in sorted((output / "20-extraction/cards").glob("F*.json")):
                        if args.limit and calls >= args.limit:
                            result["skipped"] += 1; continue
                        status = extract_figure(output,card,config,args.force)
                        result[status] += 1
                        if status != "cached":
                            calls += 1
                        if status == "failed":
                            failures += 1
                    result["source_search"] = search_pending(output)
                result["link_errors"] = render(output)
                failures += bool(result["link_errors"])
                print(json.dumps(result,ensure_ascii=False),flush=True)
            return 2 if failures else 0
        output = args.package.resolve()
        if args.command=='label-source-links':
            from .source_links import generate_source_labels
            run=generate_source_labels(output,read_json(args.config))
            errors=render(output)
            print(json.dumps({'label_run_id':run['id'],'link_errors':errors},ensure_ascii=False));return 2 if errors else 0
        if args.command=='rebind-report':
            from .report_analysis import rebind_saved_report
            run=rebind_saved_report(output,read_json(args.config))
            errors=render(output)
            print(json.dumps({'analysis_run_id':run['id'],'link_errors':errors},ensure_ascii=False));return 2 if errors else 0
        if args.command == 'summarize-report':
            from .report_analysis import plan_report, extract_text_facts, analyze_report, materialize_report
            from .source_check import check_sources
            config=read_json(args.config)
            plan_report(output,config)
            extract_text_facts(output,config)
            run=materialize_report(output,analyze_report(output,config))
            from .source_links import generate_source_labels
            generate_source_labels(output,config)
            try:sources=check_sources(output,config)
            except (RuntimeError,ValueError,OSError) as exc:sources={'issue':str(exc)}
            errors=render(output)
            print(json.dumps({'analysis_run_id':run['id'],'sources':sources,'link_errors':errors},ensure_ascii=False))
            return 2 if errors else 0
        if args.command == "audit":
            from .report_audit import audit_report
            from .source_check import check_sources
            result=audit_report(output,read_json(args.config))
            result['source_check']=check_sources(output,read_json(args.config))
            result['link_errors']=render(output)
            print(json.dumps(result,ensure_ascii=False));return 2 if result['link_errors'] else 0
        if args.command == "verify-sources":
            from .source_check import check_sources
            result=check_sources(output,read_json(args.config),read_json(args.settings),args.point_ids,args.force)
            result['link_errors']=render(output)
            status_path=output/'runs/pipeline-latest.json'
            if status_path.exists():
                status=read_json(status_path)
                status.update(source_check=result,source_check_updated_at=now())
                write_json(status_path,status)
            print(json.dumps(result,ensure_ascii=False));return 2 if result['link_errors'] else 0
        if args.command == "resume":
            from .pipeline import resume_report
            return resume_report(output,read_json(args.config))
        if args.command == "summarize-home":
            from .reader import summarize_home
            summarize_home(output,read_json(args.config))
            errors=render(output);print(json.dumps({'link_errors':errors}));return 2 if errors else 0
        if args.command == "explain":
            from .reader import explain_evidence
            explain_evidence(output,read_json(args.config))
            errors=render(output);print(json.dumps({'link_errors':errors}));return 2 if errors else 0
        if args.command == "render":
            errors = render(output); print(json.dumps({"link_errors":errors})); return 2 if errors else 0
        if args.command == "search":
            print(json.dumps(search_pending(output))); render(output)
        if args.command == "review":
            from .review import review_point
            print(review_point(output,args.point_id,args.decision,args.reviewer,args.reason)); render(output)
        if args.command == "chart":
            from .charts import generate_chart
            print(generate_chart(output,args.point_ids,args.title)); render(output)
        return 0
    except Exception as exc:
        if not isinstance(exc,(ValueError,RuntimeError)):
            import traceback
            traceback.print_exc()
        print("Error: " + (str(exc) if isinstance(exc,(ValueError,RuntimeError)) else type(exc).__name__),file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
