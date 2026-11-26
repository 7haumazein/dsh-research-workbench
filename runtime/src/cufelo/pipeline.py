"""Independent API pipeline; preserve valid evidence and always attempt export."""
import json

from .export import render
from .ingest import import_report, import_current_report
from .provenance import search_pending
from .source_check import check_sources
from .quality import check_candidate_semantics
from .report_analysis import analyze_report, dataset, extract_text_facts, materialize_report, plan_report
from .storage import now, read_json, write_json, stored_path
from .vision import extract_figure
from .progress import emit


def run_package(output, config, source):
    status={'source':source,'package':stored_path(output),'started_at':now(),
            'content_generator':'dsh_deepseek' if config.get('base_url')=='dsh://host' else 'qwen_api','renderer':'cufelo_python','issues':[]}
    def attempt(stage, action):
        emit(stage,phase='preparing',detail='正在处理')
        try:
            value=action()
            if isinstance(value,dict):
                status['issues'].extend(dict(record,stage=stage) for record in value.get('layout_binding_records',[]) if record.get('error'))
                if stage in ('audit-report','verify-sources'):status['issues'].extend(dict(record,stage=stage) for record in value.get('issues',[]))
            return value
        except (RuntimeError,ValueError,KeyError,TypeError,IndexError,FileNotFoundError) as exc:
            status['issues'].append({'stage':stage,'error':str(exc)[:800]})
            print(stage+': incomplete; continuing with saved evidence',flush=True)
            return None

    from .report_audit import audit_report
    audit=attempt('audit-report',lambda:audit_report(output,config))
    status['source_check']=attempt('verify-sources',lambda:check_sources(output,config))
    attempt('plan-report',lambda:plan_report(output,config))
    context_path=output/'20-extraction/report-context.json'
    if not context_path.exists():
        # Input registry only: no authored thesis, conclusions or fabricated facts.
        data=dataset(output)
        candidate={k:'' for k in ('overview','author_thesis','prior_narrative','new_narrative','trigger')}
        candidate.update(confirmation_signals=[],key_metrics=[],financial_questions=[],
                         source_anchors=[b['id'] for b in data['blocks']],limitations=['全文阅读说明暂缺，使用原文索引继续。'],
                         figure_focus=[{'figure_id':f['id'],'question':'','role':'other'} for f in data['figures']])
        write_json(context_path,{'id':'input-registry','candidate':candidate,'content_origin':'input_registry',
                                'fingerprint':'input-registry','model':config['model'],'base_url':config['base_url']})
    failed=[]
    for path in sorted((output/'20-extraction/cards').glob('F*.json')):
        result=attempt(path.stem,lambda:extract_figure(output,path,config,prompt_version='v2'))
        if result=='failed':
            card=read_json(path)
            error=read_json(output/f"20-extraction/vision-runs/{card['id']}/{card['last_error_run_id']}.json")['error']
            result=attempt(path.stem,lambda:extract_figure(output,path,config,force=True,prompt_version='v2',repair_error=error))
        if result not in ('success','cached'):failed.append(path.stem)
    status['figure_failures']=failed
    attempt('semantic-check',lambda:check_candidate_semantics(output))
    attempt('extract-text-facts',lambda:extract_text_facts(output,config))
    run=attempt('synthesize-report',lambda:materialize_report(output,analyze_report(output,config)))
    if run:status['analysis_run_id']=run['id']
    if run:
        # Summary extraction can create new key facts after the initial audit.
        # Verify those citations too; the initial audit alone cannot cover them.
        claims=read_json(output/'20-extraction/report-analysis.json')['candidate']['claims']
        cited=list(dict.fromkeys(pid for claim in claims for pid in claim.get('point_ids',[])))
        if cited:status['summary_source_check']=attempt('verify-sources',lambda:check_sources(output,config,point_ids=cited))
    from .source_links import generate_source_labels
    if run:attempt('label-source-links',lambda:generate_source_labels(output,config))
    from .reader import explain_evidence
    explanations=attempt('reader',lambda:explain_evidence(output,config))
    if explanations:status['issues'].extend(explanations.get('issues',[]))
    # An unavailable optional stage never prevents delivery of original evidence.
    emit('export',phase='working',detail='整理页面、原文链接和知识包文件')
    errors=render(output)
    status.update(link_errors=errors,finished_at=now(),structural_success=not errors,
                  status='partial' if status['issues'] or failed or errors else 'review_required')
    write_json(output/'runs/pipeline-latest.json',status)
    print(json.dumps(status,ensure_ascii=False),flush=True)
    return 0


def resume_report(output,config):
    previous=read_json(output/'runs/pipeline-latest.json')
    return run_package(output,config,previous['source'])


def process_reports(reports, output_root, config, revision=None):
    sources=[reports] if (reports/'report.md').exists() else sorted(p.parent for p in reports.glob('*/report.md'))
    if not sources:raise ValueError('No report.md found')
    failures=0
    for source in sources:
        try:
            output=import_report(source,output_root,revision) if revision else import_current_report(source,output_root)
            print('Processing '+source.name,flush=True)
            run_package(output,config,source.name)
        except (RuntimeError,ValueError,KeyError,TypeError,OSError) as exc:
            failures+=1
            print(json.dumps({'source':source.name,'status':'failed','error':str(exc)[:800]},ensure_ascii=False),flush=True)
    return 2 if failures else 0


