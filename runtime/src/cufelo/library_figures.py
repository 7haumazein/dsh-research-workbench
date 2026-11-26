"""Read actual report images through the DSH host before selecting viewpoint evidence."""
import json
import re
from pathlib import Path
from .storage import ROOT,digest,read_json,write_json
from .gateway import completion,parse_content
from .reader_selection import archive_notes
from .progress import emit


def prepare_figures(root,state,config):
    root=Path(root);store=archive_notes(root,state);evidence={};runs=[]
    prompt=(ROOT/'prompts/library-figure-v1.md').read_text(encoding='utf-8')
    for report in state['reports']:
        if not report.get('package'):continue
        package=(root/report['package']).resolve()
        marker=package/'runs/input-fingerprint.json'
        if not marker.exists() or read_json(marker).get('sha256')!=report.get('hash'):continue
        for path in sorted((package/'20-extraction/cards').glob('F*.json')):
            card=read_json(path);image=(package/'00-source'/card['image_path']).resolve()
            if not image.is_relative_to((package/'00-source').resolve()) or not image.is_file():continue
            fingerprint=digest(image.read_bytes()+prompt.encode())
            run_path=root/'.research-runs'/('figure-'+fingerprint+'.json')
            previous=read_json(run_path) if run_path.exists() else {}
            if previous.get('status')=='accepted':candidate=previous['candidate']
            else:
                emit('vision',phase='working',detail='DSH识别研报原图 '+card['id'])
                record={'image_sha256':digest(image.read_bytes()),'prompt_sha256':digest(prompt.encode()),'status':'received'}
                try:
                    response,_=completion({**config,'enable_thinking':False,'max_output_tokens':1800,'timeout_seconds':180},prompt,image_path=image)
                    record['raw_response']=response;write_json(run_path,record)
                    candidate=parse_content(response)
                    if candidate.get('kind') not in ('chart','table','diagram','logo','other'):raise ValueError('Invalid image kind')
                    if any(not isinstance(candidate.get(k),str) for k in ('title','summary')):raise ValueError('Missing image description')
                    record.update(status='accepted',candidate=candidate);write_json(run_path,record)
                except Exception as exc:
                    record.update(status='failed',error=str(exc));write_json(run_path,record)
                    runs.append({'report':report['id'],'figure':card['id'],'status':'failed','run':run_path.relative_to(root).as_posix()});continue
            runs.append({'report':report['id'],'figure':card['id'],'status':'accepted','run':run_path.relative_to(root).as_posix()})
            destination=f"研报/{report['id']}/卡片/原图/{card['id']}"
            evidence[destination]={**candidate,'run':run_path.relative_to(root).as_posix()}
            name=destination+'.md'
            if name in store['notes']:
                text=store['notes'][name]
                text=re.sub(r'\A# [^\n]+','# '+candidate['title'],text,count=1)
                text=re.sub(r'## 核心解释\n.*?(?=\n## |\Z)',lambda _:'## 核心解释\n\n'+candidate['summary']+'\n',text,count=1,flags=re.S)
                store['notes'][name]=text
                if (root/name).is_file():(root/name).write_text(text,encoding='utf-8')
    write_json(root/'.research-cache/reader-records.json',store)
    state['figure_evidence']=evidence
    write_json(root/'.research-cache/figure-reading.json',{'items':runs})
    return runs
