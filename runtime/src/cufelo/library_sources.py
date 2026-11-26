"""Retry unresolved quarterly facts through the host model and refresh bound details."""
import os
import re
from pathlib import Path
from .storage import read_json,write_json


def update_quarter_sources(root,state,config):
    from .reader_selection import archive_notes
    from .source_check import check_sources,period_key,source_markdown
    from .source_derivations import quarter_flow
    root=Path(root).resolve();store=archive_notes(root,state);results=[]
    candidates={}
    # Legacy libraries lived under their artifact tree; new ones store a relative locator.
    artifacts=next((p for p in root.parents if p.name=='artifacts'),None)
    if artifacts:
        for marker in artifacts.glob('*/*/runs/input-fingerprint.json'):
            candidates[read_json(marker).get('sha256')]=marker.parent.parent
    for report in state['reports']:
        package=(root/report['package']).resolve() if report.get('package') else candidates.get(report.get('hash'))
        if package is None:continue
        marker=package/'runs/input-fingerprint.json'
        if not marker.is_file() or read_json(marker).get('sha256')!=report.get('hash'):continue
        report['package']=os.path.relpath(package,root).replace('\\','/')
        paths={}
        for view in state['views']:
            for source in view['sources']:
                if source['report']==report['id']:
                    for pid in re.findall(r'/数据/(D\d+)(?:\||\]\])',source.get('block','')):
                        paths[pid]=package/'20-extraction/data-points'/f'{pid}.json'
        pending=[]
        for pid,path in paths.items():
            if not path.is_file():continue
            point=read_json(path)
            if (point.get('content_type')=='actual' and quarter_flow(point)
                and point.get('source_check',{}).get('status') in ('insufficient','unavailable','needs_clarification','source_located')):
                pending.append(pid)
        if pending:
            local_config=dict(config)
            if artifacts:local_config['source_cache_dir']=str(artifacts.parent/'cache/source-documents')
            result=check_sources(package,local_config,settings={'model_timeout_seconds':180},point_ids=pending,force=True)
            results.append({'report':report['id'],'points':pending,'model_calls':result.get('model_calls',0)})
        from .reader_errors import collect_errors,error_summary
        points={p.stem:read_json(p) for p in (package/'20-extraction/data-points').glob('D*.json')}
        calculations=package/'20-extraction/calculation-checks.json'
        errors,annotations=collect_errors(points,read_json(calculations) if calculations.exists() else [])
        summary=error_summary(errors,points).split('## 错误汇总',1)[1].strip()
        report['errors']=summary.replace('[[数据/',f"[[研报/{report['id']}/数据/")
        report['error_point_ids']=list(annotations)
        write_json(package/'20-extraction/reader-errors.json',{'errors':errors,'annotations':annotations})
        for pid in paths:
            name=f"研报/{report['id']}/数据/{pid}.md"
            if name not in store['notes'] or not paths[pid].is_file():continue
            text=store['notes'][name];section=source_markdown(package,read_json(paths[pid]))
            section=re.sub(r'\[\[(?!研报/|首页\|)([^\]]+)\]\]',lambda m:'[['+f"研报/{report['id']}/"+m[1]+']]',section)
            text=re.sub(r'### 数据来源\n.*?(?=\n## |\Z)',lambda _:section.rstrip()+'\n',text,count=1,flags=re.S)
            store['notes'][name]=text
            path=root/name
            if path.is_file():path.write_text(text,encoding='utf-8')
    write_json(root/'.research-cache/reader-records.json',store)
    return results
