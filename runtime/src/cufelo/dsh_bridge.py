from pathlib import Path
"""Local workbench for the DSH adapter; no implicit model/provider changes."""
import json
import mimetypes
import os
import secrets
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote, urlparse

from .storage import ROOT, read_json, write_json
from .pdf_converter import executable

TOKEN=os.environ.get('RESEARCH_BRIDGE_TOKEN') or secrets.token_urlsafe(32)
JOBS={}
SUBMIT_LOCK=threading.Lock()
BRIDGE_VERSION='0.3.35'


def reports():
    rows=[]
    for p in sorted((ROOT/'workspace/artifacts').glob('*_处理结果/当前结果')):
        manifest=p/'00-source/import-manifest.json'
        if manifest.exists():rows.append({'id':p.parent.name,'title':read_json(manifest)['report_id'],
            'package':p.relative_to(ROOT).as_posix(),'mode':'saved_evidence'})
    return rows


def refresh(report_id):
    row=next((r for r in reports() if r['id']==report_id),None)
    if not row:raise ValueError('未找到已有MD研报')
    job={'id':uuid.uuid4().hex,'status':'running','report':row['title'],
         'mode':'saved_evidence','detail':'读取已有MD与保存证据，重新生成阅读结果；本次不调用模型'}
    JOBS[job['id']]=job
    def run():
        try:
            from .export import render
            errors=render(ROOT/row['package'])
            job.update(status='completed' if not errors else 'partial',link_errors=len(errors),
                url='/results/'+row['package']+'/40-obsidian/首页.html')
        except Exception as exc:job.update(status='failed',error=type(exc).__name__+': '+str(exc))
    threading.Thread(target=run,daemon=True).start()
    return job


def convert_upload(content):
    from .pdf_converter import convert
    identifier = uuid.uuid4().hex
    base = ROOT / 'workspace/pdf-imports' / identifier
    base.mkdir(parents=True)
    pdf = base / 'input.pdf'
    pdf.write_bytes(content)
    job = {'id': identifier, 'status': 'running', 'detail': '正在转换PDF并导入原文与图片'}
    JOBS[identifier] = job
    def run():
        try:
            from .ingest import import_report
            output = convert(pdf, base / 'converted')
            package = import_report(output, ROOT / 'workspace/artifacts', 'r001', output_name='PDF-' + identifier)
            job.update(status='completed', detail='PDF转换及原文导入完成；尚未执行模型分析',
                       source_dir=output.relative_to(ROOT).as_posix(), package=str(package))
        except Exception as exc:
            job.update(status='failed', error=str(exc), detail='PDF转换或导入失败')
    threading.Thread(target=run, daemon=True).start()
    return job

def start_selected(data):
    with SUBMIT_LOCK:
        running=next((j for j in JOBS.values() if j.get('kind')=='research' and j['status']=='running'),None)
        if running:return dict(running,already_running=True)
        return _start_selected(data)

def _start_selected(data):
    from .knowledge_increment import process_library
    if 'md_path' in data:
        data={**data,'input_kind':'md','input_path':data['md_path'],'topic':Path(data['md_path']).stem,'mode':'new'}
    job={'id':uuid.uuid4().hex,'status':'running','detail':'正在更新知识库页面' if data.get('action')=='refresh' else '正在调用 DSH DeepSeek 分析并整理知识库'}
    job.update(kind='research',report_name=Path(data.get('input_path') or data.get('md_path') or data.get('output_dir','知识库')).name,
               input_path=data.get('input_path',''),output_dir=data.get('output_dir',''),topic=data.get('topic',''),mode=data.get('mode',''))
    JOBS[job['id']]=job
    def run():
        try:
            from .personal_skills import SELECTION,snapshot,catalog
            from .progress import OBSERVER
            chosen=snapshot(data.get('skills',[s['id'] for s in catalog() if s['enabled']]))
            skill_token=SELECTION.set(chosen)
            progress_token=OBSERVER.set(lambda event:job.update(progress=event))
            try:result=process_library(data)
            finally:SELECTION.reset(skill_token);OBSERVER.reset(progress_token)
            job.update(result,status='partial' if result.get('partial') else 'completed',detail='Obsidian知识库：'+str(result['destination'])+'\n打开库内 首页.md 阅读。\n下次选择“拓展已有知识库”，知识库路径填写：'+str(result['destination'])+('；整理未完成：'+result['digest_error'] if result.get('digest_error') else ''))
        except Exception as exc: job.update(status='failed',error=str(exc),detail='处理失败')
    threading.Thread(target=run,daemon=True).start()
    return job

class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def send(self,status,value,kind='application/json; charset=utf-8'):
        body=json.dumps(value,ensure_ascii=False).encode() if isinstance(value,(dict,list)) else value
        if isinstance(body,str):body=body.encode('utf-8')
        self.send_response(status);self.send_header('Content-Type',kind)
        self.send_header('Cache-Control','no-store');self.end_headers();self.wfile.write(body)
    def do_GET(self):
        path=unquote(urlparse(self.path).path)
        if path=='/api/health':return self.send(200,{'status':'ok','plugin':'research-workbench','version':BRIDGE_VERSION,'pdf_converter':executable().is_file(),'capabilities':['skills/draft','skills/confirm','skills/toggle']})
        if path=='/api/reports':return self.send(200,reports())
        if path=='/api/research-task':
            tasks=[j for j in list(JOBS.values()) if j.get('kind')=='research']
            active=next((j for j in tasks if j['status']=='running'),None)
            return self.send(200,active or (tasks[-1] if tasks else {}))
        if path=='/api/skills':
            from .personal_skills import catalog
            return self.send(200,catalog())
        if path.startswith('/api/jobs/'):
            job=JOBS.get(path.rsplit('/',1)[-1]);return self.send(200 if job else 404,job or {'error':'任务不存在'})
        if path=='/':
            text=(ROOT/'plugins/dsh-research/workbench.html').read_text(encoding='utf-8').replace('__TOKEN__',TOKEN)
            return self.send(200,text,'text/html; charset=utf-8')
        if path.startswith('/results/'):
            file=(ROOT/path[len('/results/'):]).resolve();base=(ROOT/'workspace/artifacts').resolve()
            if file.is_relative_to(base) and file.is_file() and '40-obsidian' in file.relative_to(base).parts:
                return self.send(200,file.read_bytes(),mimetypes.guess_type(str(file))[0] or 'application/octet-stream')
        self.send(404,{'error':'不存在'})
    def do_POST(self):
        if self.headers.get('X-Research-Token')!=TOKEN:return self.send(403,{'error':'需要工作台会话'})
        origin=self.headers.get('Origin')
        if origin and origin not in ('http://127.0.0.1:3081','http://localhost:3081'):return self.send(403,{'error':'来源不允许'})
        try:
            if self.path=='/api/pdf':
                return self.send(202,convert_upload(self.rfile.read(int(self.headers.get('Content-Length','0')))))
            data=json.loads(self.rfile.read(int(self.headers.get('Content-Length','0'))))
            if self.path=='/api/open-obsidian':
                from .obsidian_launch import open_library
                return self.send(200,open_library(data['path']))
            if self.path=='/api/model-activity':
                import urllib.request
                if not os.environ.get('DSH_MODEL_URL'):return self.send(200,[])
                request=urllib.request.Request(os.environ['DSH_MODEL_URL'],headers={'Authorization':'Bearer '+os.environ['DSH_MODEL_TOKEN']})
                with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request,timeout=5) as response:
                    return self.send(200,json.load(response))
            if self.path=='/api/choose':
                from .local_selection import choose
                return self.send(200,{'path':choose(data['kind'])})
            if self.path=='/api/skills/draft':
                from .personal_skills import draft
                if data.get('intent') not in ('create_skill','update_skill'):raise ValueError('需要明确新增或更新Skill')
                request=str(data.get('request','')).strip()
                if not request:raise ValueError('请描述研究方法')
                job={'id':uuid.uuid4().hex,'status':'running','detail':'DeepSeek正在整理个人Skill'}
                JOBS[job['id']]=job
                def generate():
                    try:job.update(draft=draft(request,data.get('skill_id')),status='completed')
                    except Exception as exc:job.update(status='failed',error=str(exc))
                threading.Thread(target=generate,daemon=True).start()
                return self.send(202,job)
            if self.path=='/api/skills/confirm':
                from .personal_skills import confirm
                return self.send(200,confirm(data['draft_id']))
            if self.path=='/api/skills/toggle':
                from .personal_skills import toggle
                return self.send(200,toggle(data['skill_id'],data['enabled']))
            if self.path=='/api/skills/delete':
                from .personal_skills import delete
                return self.send(200,delete(data['skill_id']))
            if self.path=='/api/process-selected':return self.send(202,start_selected(data))
            if self.path=='/api/inspect-image':
                # User-selected image inspection uses the same host connection as
                # report processing; no external process credentials are needed.
                from .gateway import completion,parse_content
                image=Path(data['image_path']).resolve()
                if not image.is_file():raise ValueError('图片不存在')
                job={'id':uuid.uuid4().hex,'status':'running','detail':'DeepSeek正在读取原图'}
                JOBS[job['id']]=job
                def inspect():
                    try:
                        response,_=completion({'max_output_tokens':2000,'timeout_seconds':180,'enable_thinking':False},'观察图片，返回JSON {"description":"图片实际内容的中文描述"}。',image)
                        job.update(status='completed',result=parse_content(response))
                    except Exception as exc:job.update(status='failed',error=str(exc))
                threading.Thread(target=inspect,daemon=True).start()
                return self.send(202,job)
            if self.path=='/api/process':return self.send(202,refresh(data['report_id']))
            if self.path=='/api/personal-skill-draft':
                if data.get('intent')!='create_skill':raise ValueError('只有明确新增Skill才保存草稿')
                request=str(data.get('request','')).strip()
                if not request:raise ValueError('请填写研究方法')
                identifier=uuid.uuid4().hex
                write_json(ROOT/f'workspace/personal-skills/drafts/{identifier}.json',{'id':identifier,'request':request,'status':'draft','enabled':False})
                return self.send(201,{'id':identifier,'status':'draft','detail':'已保存个人方法草稿，尚未生成或启用Skill；待DeepSeek连接后整理确认'})
            return self.send(404,{'error':'不存在'})
        except (ValueError,KeyError,TypeError,OSError,RuntimeError) as exc:self.send(400,{'error':str(exc)})


def main():
    server=ThreadingHTTPServer(('127.0.0.1',3081),Handler)
    if os.environ.get('RESEARCH_PARENT_PIPE')=='1':
        def parent_closed():
            import sys
            sys.stdin.buffer.read()
            server.shutdown()
        threading.Thread(target=parent_closed,daemon=True).start()
    print('Research workbench: http://127.0.0.1:3081',flush=True)
    server.serve_forever()


if __name__=='__main__':main()








