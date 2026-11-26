"""Publish only the reader notes reachable from selected evidence; preserve ownership."""
import json
import hashlib
import re
from pathlib import Path
from urllib.parse import unquote
from .storage import write_json


def store_path(root):return Path(root)/'.research-cache/reader-records.json'


def read_store(root):
    path=store_path(root)
    return json.loads(path.read_text(encoding='utf-8')) if path.exists() else {'notes':{},'managed':[]}


def archive_notes(root,state):
    root=Path(root);store=read_store(root);managed=set(store['managed'])
    for report in state['reports']:
        folder=root/'研报'/report['id'];manifest=folder/'_meta/manifest.json'
        if not manifest.exists():continue
        files=json.loads(manifest.read_text(encoding='utf-8')).get('files',{})
        for name in files:
            path=(folder/name).resolve()
            if not path.is_relative_to(root.resolve()) or path.suffix not in ('.md','.html','.canvas'):continue
            relative=path.relative_to(root.resolve()).as_posix();managed.add(relative)
            if path.suffix=='.md':managed.add(path.with_suffix('.html').relative_to(root.resolve()).as_posix())
            if path.is_file() and path.suffix in ('.md','.canvas'):
                digest=hashlib.sha256(path.read_bytes()).hexdigest()
                if relative not in store['notes'] or digest!=store.get('published_hashes',{}).get(relative):
                    store['notes'][relative]=path.read_text(encoding='utf-8-sig')
    store['managed']=sorted(managed);write_json(store_path(root),store)
    return store


def read_note(root,destination,store=None):
    root=Path(root);name=destination.split('#',1)[0]
    if not name.endswith('.md'):name+='.md'
    path=(root/name).resolve()
    if not path.is_relative_to(root.resolve()):return None
    if path.is_file():return path.read_text(encoding='utf-8-sig')
    return (store or read_store(root))['notes'].get(path.relative_to(root.resolve()).as_posix())


def targets(text):
    for match in re.finditer(r'!?\[\[([^\]]+)\]\]',text):yield match[1].split('|',1)[0].replace('\\','')
    for match in re.finditer(r'!?\[[^\]]*\]\(([^)]+)\)',text):
        dest=match[1]
        if not re.match(r'[a-zA-Z]+:',dest):yield unquote(dest)


def publish_selection(root,state):
    root=Path(root);digest=state.get('reading_digest',{})
    if digest.get('version')!=2:return None
    store=archive_notes(root,state);items=digest['catalog']
    from .knowledge_support import TOKEN
    from .report_identity import label
    # Each report retains its own host-authored analysis, independent of library merging.
    for report in state['reports']:
        rid=report['id'];folder=root/'研报'/rid;folder.mkdir(parents=True,exist_ok=True)
        title=report.get('name') or label(report.get('identity',{}))
        nav='[[研报/'+rid+'/首页|首页]] · [[研报/'+rid+'/信息|信息]]'
        (folder/'入口.md').write_text('# '+title+'\n\n'+nav+'\n',encoding='utf-8')
        lines=['# '+title,'',nav,'','[[首页|返回知识库]]','']
        seen=set()
        for view in state['views']:
            for source in view['sources']:
                if source['report']!=rid:continue
                index=source.get('claim_index')
                if index in seen:continue
                seen.add(index)
                heading=source.get('comparison',{}).get('title') or view['title']
                block=source.get('block') or source.get('statement','')
                block=re.sub(r'(?m)^研报出处：[^\n]*\n?', '',block)
                lines+=['## '+heading,'',block,'']
        (folder/'首页.md').write_text('\n'.join(lines),encoding='utf-8')
        info=['# 研报信息','',nav,'',title,'',label(report.get('identity',{})),'']
        if (folder/'附件/原研报.pdf').is_file():info+=['[[研报/'+rid+'/附件/原研报.pdf|打开原版 PDF]]','']
        info+=['[[信息贡献|查看本篇在知识库中的贡献]]','']
        (folder/'信息.md').write_text('\n'.join(info),encoding='utf-8')
    index=['# 研报','','[[首页|返回知识库]]','']
    index+=['- [[研报/'+r['id']+'/入口|'+(r.get('name') or label(r.get('identity',{})))+']]' for r in state['reports']]
    (root/'研报索引.md').write_text('\n'.join(index)+'\n',encoding='utf-8')
    queue=['首页.md','信息贡献.md','研报索引.md']+([] if state.get('obsidian_only') else ['知识库总览.md'])+['研报/'+r['id']+'/首页.md' for r in state['reports']]
    keep=set();missing=[]
    while queue:
        relative=queue.pop();name=relative.split('#',1)[0]
        if not name:continue
        if name.endswith('.html'):name=name[:-5]+'.md'
        path=(root/name).resolve()
        if not path.is_relative_to(root.resolve()):continue
        if path.suffix=='' or (not path.exists() and name+'.md' in store['notes']):path=Path(str(path)+'.md')
        relative=path.relative_to(root.resolve()).as_posix()
        if relative in keep:continue
        keep.add(relative)
        if not path.exists() and relative in store['notes']:
            path.parent.mkdir(parents=True,exist_ok=True);path.write_text(store['notes'][relative],encoding='utf-8')
        if not path.is_file():missing.append(relative);continue
        if path.suffix!='.md':continue
        text=path.read_text(encoding='utf-8-sig')
        if '/数据/' in relative:
            context=re.search(r'指标：(.*?)；期间：(.*?)。',text)
            if context:
                text=re.sub(r'\A# [^\n]+','# '+context[1]+' · '+context[2],text,count=1)
                path.write_text(text,encoding='utf-8')
        if '/数据/' in relative and '## 在核心观点中的作用' in text:
            text=text.split('## 在核心观点中的作用',1)[0].rstrip()+'\n\n[[首页|查看当前知识库观点]]\n'
            path.write_text(text,encoding='utf-8')
        if not state.get('obsidian_only'):keep.add(path.with_suffix('.html').relative_to(root.resolve()).as_posix())
        queue.extend(targets(text))
    if missing:raise ValueError('所选证据缺少资料页：'+'、'.join(missing))
    removed=[]
    for relative in store['managed']:
        path=(root/relative).resolve()
        if not path.is_relative_to(root.resolve()):raise ValueError('资料页清理超出知识库')
        if relative not in keep and path.is_file():removed.append(relative)
    plan={'kept':sorted(keep),'removed':removed}
    write_json(root/'.research-cache/reader-selection.json',plan)
    for relative in removed:(root/relative).unlink()
    store['published_hashes']={relative:hashlib.sha256((root/relative).read_bytes()).hexdigest()
                               for relative in keep if (root/relative).is_file() and Path(relative).suffix=='.md'}
    write_json(store_path(root),store)
    return plan
