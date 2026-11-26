"""One report, one action; historical revisions remain on disk."""
import json
import os
import subprocess
import sys
import threading
import uuid
import time
from pathlib import Path
from datetime import datetime
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import quote, unquote, urlparse
import yaml
from .storage import ROOT, within, read_json, digest, stored_path, project_path, cli_command
from .progress import LABELS


def progress_snapshot(log,started_at,report,busy=True):
    now=time.time();events=[];text=''
    if log and log.is_file():
        with log.open('rb') as stream:
            stream.seek(max(0,log.stat().st_size-262144));text=stream.read().decode('utf-8',errors='replace')
        for line in text.splitlines():
            if line.startswith('CUFELO_PROGRESS '):
                try:events.append(json.loads(line[len('CUFELO_PROGRESS '):]))
                except ValueError:pass
    current=events[-1] if events else {}
    if not current:
        # Existing jobs started before progress events were introduced remain visible.
        for line in text.splitlines():
            stage=line.split(':',1)[0]
            if stage in LABELS:current={'stage':stage,'title':LABELS[stage]}
        current.update(detail='任务仍在处理；已接收回复，继续处理后续批次' if 'explain-evidence:' in text else '等待本步骤完成',phase='legacy')
    history=[]
    for event in events:
        label=event.get('title','')+'：'+event.get('detail','')
        if not history or history[-1]!=label:history.append(label)
    elapsed_end=now if busy or not log or not log.exists() else log.stat().st_mtime
    current=dict(current,report=report,elapsed_seconds=max(0,int(elapsed_end-started_at)),busy=busy,
                 recent=history[-5:],updated_seconds_ago=int(now-current.get('updated_at',log.stat().st_mtime if log and log.exists() else now)))
    if current.get('request_started_at'):current['request_elapsed_seconds']=max(0,int(now-current['request_started_at']))
    if not busy:current.update(title='本次处理已结束',detail='可点击研报名称查看结果',phase='finished')
    return current


def report_catalog():
    items={}
    for path in sorted((ROOT/'reports').glob('*/report.md')):
        metadata_path=path.parent/'metadata.yaml'
        metadata=yaml.safe_load(metadata_path.read_text(encoding='utf-8-sig')) if metadata_path.exists() else {}
        metadata=metadata or {}
        rid=metadata.get('report_id',path.parent.name)
        entry=items.setdefault(rid,{'id':rid,'label':path.parent.name,'source':None,'package':None,'url':None})
        entry['source']=path.parent.name
        entry['label']=path.parent.name
    newest={}
    for path in (ROOT/'workspace/artifacts').glob('*/*/40-obsidian/精要.html'):
        package=path.parents[1]
        status_path=package/'runs/pipeline-latest.json'
        if status_path.exists() and read_json(status_path).get('status')=='failed':continue
        manifest=read_json(package/'00-source/import-manifest.json')
        rid=manifest['report_id'];metadata=manifest['metadata']
        entry=items.setdefault(rid,{'id':rid,'label':rid,'source':None,'package':None,'url':None})
        rank=(path.stat().st_mtime_ns,package.name)
        if rank<=newest.get(rid,(-1,'')):continue
        newest[rid]=rank
        named=path.with_name(rid+'_研报精要.html')
        if named.exists():path=named
        entry.update(package=package.relative_to(ROOT/'workspace/artifacts').as_posix(),url='/packages/'+quote(path.relative_to(ROOT/'workspace/artifacts').as_posix(),safe='/'))
    return sorted(items.values(),key=lambda item:item['id'])


def prepared_failure(report,config):
    source=ROOT/'reports'/report
    metadata_path=source/'metadata.yaml'
    metadata=yaml.safe_load(metadata_path.read_text(encoding='utf-8-sig')) if metadata_path.exists() else {}
    for status_path in sorted((ROOT/'workspace/artifacts').glob('*/*/runs/pipeline-latest.json'),key=lambda p:p.stat().st_mtime,reverse=True):
        status=read_json(status_path)
        if status.get('source')!=report or status.get('status') not in ('failed','partial'):continue
        package=status_path.parents[1]
        context_path=package/'20-extraction/report-context.json'
        if not context_path.exists():continue
        context=read_json(context_path)
        if context.get('model')!=config['model'] or context.get('base_url')!=config['base_url']:continue
        manifest=read_json(package/'00-source/import-manifest.json')
        if (metadata or {})!=manifest['metadata']:continue
        if digest((source/'report.md').read_bytes())!=manifest.get('report_bytes_sha256',manifest['report_sha256']):continue
        if any(not within(source,a['path']).is_file() or digest(within(source,a['path']).read_bytes())!=a['sha256'] for a in manifest['assets']):continue
        cards=list((package/'20-extraction/cards').glob('F*.json'))
        return package
    return None


def failure_message(log):
    text=log.read_text(encoding='utf-8',errors='replace')
    if 'Claim prose must move Arabic numbers' in text:
        return '论述生成未通过校验：正文解释中出现了年份或数字。已保存前面的阅读和识图结果，可点击处理继续。'
    if 'API transport failed:' in text or 'Network unavailable or timeout' in text:
        return '模型接口连接或响应超时。已保留结果，请确认校内网络可用后再处理。'
    if 'synthesize-report failed' in text:
        return '研报论述生成未完成。已保存前面的阅读和识图结果，可点击处理继续。'
    return '处理未完成，已保留之前的结果；详情见 workspace/cache 中的任务日志。'


PAGE='''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>研报处理</title>
<style>body{max-width:900px;margin:40px auto;padding:0 24px;font:17px/1.8 system-ui;color:#25343d}button{padding:9px 16px;font:inherit;cursor:pointer}a{color:#17697d}.report{padding:20px 0;border-bottom:1px solid #dde5e9;display:flex;align-items:center;justify-content:space-between;gap:20px}.note{color:#637580;font-size:14px}</style>
<h1>研报处理</h1><p>把完整研报文件夹放入项目的 reports 文件夹，刷新后即可处理。每份研报只显示当前结果。</p>
<p id="route" class="note"></p><button id="refresh-list" onclick="refresh(true)" title="重新读取研报目录，不会开始处理">刷新列表</button> <span id="list-note" class="note"></span><p id="status">读取中…</p>
<section id="progress-box" hidden aria-live="polite" style="padding:18px 22px;background:#f2f7f8;border:1px solid #d7e5e8;border-radius:12px;margin:20px 0"><strong id="progress-title"></strong><div id="progress-report" class="note"></div><div id="progress-detail"></div><div id="progress-time" class="note"></div><ul id="progress-history" class="note"></ul></section><div id="reports"></div>
<p class="note">“处理并导出”会更新该研报的当前结果，自动完成分析、图解和导出。已完成步骤按缓存复用，不重复新建结果文件夹。</p>
<script>
let csrf='',lastListSignature='';
function duration(seconds){seconds=Math.max(0,seconds||0);return Math.floor(seconds/60)+'分'+seconds%60+'秒'}
function showProgress(p){let box=document.querySelector('#progress-box');box.hidden=!p;if(!p)return;document.querySelector('#progress-title').textContent=p.title||'准备处理';document.querySelector('#progress-report').textContent=p.report||'';let batch=p.current&&p.total?'第 '+p.current+' / '+p.total+' 批 · ':'';let item=p.item&&p.item.startsWith('F')?p.item+' · ':'';document.querySelector('#progress-detail').textContent=batch+item+(p.detail||'');let timing='本次已用 '+duration(p.elapsed_seconds);if(p.busy&&p.request_elapsed_seconds!==undefined&&['waiting','receiving'].includes(p.phase))timing+=' · 本次请求已等待 '+duration(p.request_elapsed_seconds);if(p.busy&&p.timeout_seconds)timing+=' · 单次请求超时上限 '+p.timeout_seconds+'秒';document.querySelector('#progress-time').textContent=timing;let history=document.querySelector('#progress-history');history.replaceChildren();for(let text of p.recent||[]){let li=document.createElement('li');li.textContent=text;history.append(li)}}
async function refresh(manual=false){let refreshButton=document.querySelector('#refresh-list');if(manual){refreshButton.disabled=true;refreshButton.textContent='正在刷新…'}try{let s=await(await fetch('/api/state',{cache:'no-store'})).json();csrf=s.token;let note=document.querySelector('#list-note');if(manual)note.textContent='已刷新，共 '+s.items.length+' 份研报 · '+new Date().toLocaleTimeString();else if(!note.textContent)note.textContent='共 '+s.items.length+' 份研报，列表自动更新';
document.querySelector('#route').textContent=s.route+' · '+s.model;document.querySelector('#status').textContent=s.message;
showProgress(s.progress);
let signature=JSON.stringify(s.items)+s.busy;if(signature===lastListSignature)return;lastListSignature=signature;let list=document.querySelector('#reports');list.replaceChildren();for(let item of s.items){let row=document.createElement('div');row.className='report';let text=document.createElement('div');let name=document.createElement(item.url?'a':'span');name.textContent=item.label;if(item.url){name.href=item.url;name.target='_blank'}text.append(name);if(!item.url){let note=document.createElement('div');note.className='note';note.textContent='尚未生成结果';text.append(note)}row.append(text);let b=document.createElement('button');b.textContent='处理并导出';b.disabled=s.busy||!item.source;b.onclick=async()=>{b.disabled=true;try{let r=await fetch('/api/jobs',{method:'POST',headers:{'Content-Type':'application/json','X-CUFelo-Token':csrf},body:JSON.stringify({report:item.source})});if(!r.ok){document.querySelector('#status').textContent=await r.text();return}await refresh()}catch(e){document.querySelector('#status').textContent='未能连接本地服务，请重新打开网页启动器。'}};row.append(b);list.append(row)}
}catch(e){document.querySelector('#status').textContent='本地服务未连接，请重新打开网页启动器。'}finally{if(manual){refreshButton.disabled=false;refreshButton.textContent='刷新列表'}}}
refresh();setInterval(refresh,3000);
</script></html>'''


def serve(port=8765,config_path=None):
    config_path=config_path or ROOT/'configs/model-active.json'
    state={'busy':False,'message':'请选择一份研报，点击处理并导出。','token':uuid.uuid4().hex,'job':None}
    # Restore the last completed job after service restart.
    logs=list((ROOT/'workspace/cache').glob('web-job-*.log'))
    if logs:
        last_log=max(logs,key=lambda p:p.stat().st_mtime)
        for line in reversed(last_log.read_text(encoding='utf-8',errors='replace').splitlines()):
            if not line.startswith('{'):continue
            try:previous=json.loads(line)
            except ValueError:continue
            if previous.get('status') not in ('partial','review_required'):continue
            state['job']={'log':stored_path(last_log),'started_at':datetime.fromisoformat(previous['started_at']).timestamp(),'report':previous.get('source','')}
            state['message']='结果已导出，部分内容暂缺；点击研报名称查看。' if previous['status']=='partial' else '处理和导出已完成，点击研报名称查看。'
            break
    lock=threading.Lock()
    def job(report,package=None,home_only=False):
        log=ROOT/('workspace/cache/web-job-'+uuid.uuid4().hex[:12]+'.log')
        log.parent.mkdir(parents=True,exist_ok=True)
        with lock:state['job']={'log':stored_path(log),'started_at':time.time(),'report':report}
        try:
            env=dict(os.environ,PYTHONPATH=str(ROOT/'src'),PYTHONUTF8='1',PYTHONUNBUFFERED='1')
            config=read_json(config_path)
            command=[('summarize-home' if home_only else 'explain'),str(package)] if package else ['pipeline','--reports',str(ROOT/'reports'/report)]
            args=cli_command(*(command+['--config',str(config_path)]))
            with log.open('w',encoding='utf-8') as stream:
                result=subprocess.run(args,cwd=ROOT,env=env,stdout=stream,stderr=subprocess.STDOUT)
            if result.returncode==0:
                partial='"status": "partial"' in log.read_text(encoding='utf-8',errors='replace')
                message=('结果已导出，部分内容暂缺；点击研报名称查看，之后可继续补全。' if partial else '处理和导出已完成，点击研报名称查看当前结果。')
            else:message=failure_message(log)
        except Exception as exc:
            message='处理程序未能完成，已保留日志和已有结果。'
            with log.open('a',encoding='utf-8') as stream:stream.write('\nWeb job error: '+type(exc).__name__+'\n')
        finally:
            with lock:state.update(busy=False,message=message)
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def send(self,body,kind='text/html; charset=utf-8',status=200):
            if isinstance(body,str):body=body.encode('utf-8')
            self.send_response(status);self.send_header('Content-Type',kind);self.send_header('Content-Length',str(len(body)));self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff');self.end_headers();self.wfile.write(body)
        def local(self):return self.headers.get('Host') in (f'127.0.0.1:{port}',f'localhost:{port}')
        def do_GET(self):
            if not self.local():return self.send('Invalid host',status=403)
            path=unquote(urlparse(self.path).path)
            if path=='/api/health':return self.send(json.dumps({'service':'cufelo','pid':os.getpid(),'project_root':str(ROOT)}),'application/json; charset=utf-8')
            if path=='/':return self.send(PAGE)
            if path=='/api/state':
                items=report_catalog();config=read_json(config_path)
                with lock:value=dict(state,items=items,reports=[i['source'] for i in items if i['source']],packages=[i for i in items if i['package']],model=config['model'],route=config.get('route_label','当前接口'))
                job_info=value.pop('job',None)
                value['progress']=progress_snapshot(project_path(job_info['log']) if job_info['log'] else None,job_info['started_at'],job_info['report'],value['busy']) if job_info else None
                return self.send(json.dumps(value,ensure_ascii=False),'application/json; charset=utf-8')
            if path.startswith('/packages/'):
                try:
                    rel=path[len('/packages/'):];parts=rel.split('/')
                    if len(parts)<4 or parts[2]!='40-obsidian' or any(p in ('.','..') for p in parts):raise ValueError('Invalid package')
                    dest=within(ROOT/'workspace/artifacts',rel)
                    if not dest.is_file():
                        # Old bookmarks follow a package moved to its readable current name.
                        for manifest_path in (ROOT/'workspace/artifacts').glob('*/当前结果/00-source/import-manifest.json'):
                            manifest=read_json(manifest_path)
                            if (manifest['report_id'],manifest['revision_id'])==(parts[0],parts[1]):
                                moved=manifest_path.parents[1]
                                location='/packages/'+quote(moved.relative_to(ROOT/'workspace/artifacts').as_posix()+'/'+'/'.join(parts[2:]),safe='/')
                                self.send_response(307);self.send_header('Location',location);self.send_header('Content-Length','0');self.end_headers();return
                    if not dest.is_file():raise ValueError('Invalid file')
                    import mimetypes
                    return self.send(dest.read_bytes(),mimetypes.guess_type(dest.name)[0] or 'application/octet-stream')
                except (ValueError,OSError):return self.send('页面未找到',status=404)
            return self.send('页面未找到',status=404)
        def do_POST(self):
            if not self.local() or self.headers.get('X-CUFelo-Token')!=state['token']:return self.send('Forbidden',status=403)
            if self.path!='/api/jobs':return self.send('Not found',status=404)
            try:
                size=int(self.headers.get('Content-Length','0'))
                if not 0<size<2048:raise ValueError('Invalid body')
                value=json.loads(self.rfile.read(size));package=None
                if value.get('package'):
                    relative=value['package']
                    if not isinstance(relative,str) or len(relative.split('/'))!=2 or any(part in ('.','..') for part in relative.split('/')):raise ValueError('Unknown package')
                    package=within(ROOT/'workspace/artifacts',relative)
                    if not (package/'20-extraction/report-analysis.json').is_file():raise ValueError('Unknown package')
                    report=relative
                else:
                    report=value['report']
                    if report not in [p.parent.name for p in (ROOT/'reports').glob('*/report.md')]:raise ValueError('Unknown report')
                config=read_json(config_path)
                if config.get('requires_key',True) and not os.environ.get(config['api_key_env']):return self.send('密钥未配置，请使用网页启动器。',status=400)
                with lock:
                    if state['busy']:return self.send('已有任务正在处理',status=409)
                    state.update(busy=True,message='正在处理，进展见下方。',job={'log':'','started_at':time.time(),'report':report})
                threading.Thread(target=job,args=(report,package,value.get('home_only') is True),daemon=True).start()
                return self.send('{}','application/json',202)
            except (ValueError,KeyError,TypeError):return self.send('Invalid request',status=400)
    server=ThreadingHTTPServer(('127.0.0.1',port),Handler)
    print(f'CUFEL-O: http://127.0.0.1:{port}',flush=True)
    if os.environ.get('CUFELO_NO_BROWSER')!='1':webbrowser.open(f'http://127.0.0.1:{port}')
    try:server.serve_forever()
    except KeyboardInterrupt:pass
    finally:server.server_close()
