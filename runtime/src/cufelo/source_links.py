"""Consistent source link labels, generated once by Qwen and reused across pages."""
import re
from .storage import read_json


class SourceLinks:
    def __init__(self,output):
        self.blocks={b['id']:b['text'] for b in read_json(output/'10-normalized/block-index.json')}
        path=output/'20-extraction/source-link-labels.json'
        self.labels={r['id']:r['label'] for r in read_json(path)['candidate']['anchors']} if path.exists() else {}
        for anchor,raw in self.blocks.items():
            fallback=re.sub(r'<[^>]+>|!\[[^\]]*\]\([^)]*\)|[#*>|]',' ',raw)
            fallback=re.sub(r'\s+',' ',fallback).strip()[:38]
            self.labels.setdefault(anchor,fallback or '原文段落 '+anchor)
        groups={}
        for anchor,label in self.labels.items():groups.setdefault(label,[]).append(anchor)
        for label,anchors in groups.items():
            if len(anchors)>1:
                for anchor in anchors:
                    location=re.search(r'p(\d+)-b(\d+)',anchor)
                    self.labels[anchor]=label+(' · 第'+str(int(location[1]))+'页第'+str(int(location[2]))+'段' if location else ' · '+anchor)

    def label(self,anchor):return self.labels.get(anchor,anchor)

    def links(self,anchors):
        from .export import wiki
        return ' · '.join(wiki('原文/研报原文#^'+a,self.label(a)) for a in dict.fromkeys(anchors))


def generate_source_labels(output,config):
    from .claim_evidence import MEASUREMENT
    from .report_analysis import qwen_stage
    analysis=read_json(output/'20-extraction/report-analysis.json')['candidate']
    anchors={a for c in analysis['claims'] for a in c['source_anchors']}
    for path in (output/'20-extraction/data-points').glob('D*.json'):
        dp=read_json(path)
        if dp['record_status']=='active':anchors.update(dp['source_anchors'])
    for path in (output/'20-extraction/cards').glob('F*.json'):anchors.update(read_json(path)['source_anchors'])
    blocks=[b for b in read_json(output/'10-normalized/block-index.json') if b['id'] in anchors]
    mentions=[]
    for i,c in enumerate(analysis['claims']):
        for field in ('statement','reasoning'):
            for match in MEASUREMENT.finditer(c[field]):
                mentions.append(dict(id=f'C{i+1:03}-{field}-{len(mentions)+1}',literal=match[0],statement=c['statement'],reasoning=c['reasoning'],source_anchors=c['source_anchors']))
    metadata=read_json(output/'00-source/import-manifest.json')['metadata']
    data={'blocks':[{'id':b['id'],'text':b['text']} for b in blocks], 'metadata':metadata,'numeric_mentions':mentions}
    def validate(value):
        if not isinstance(value,dict) or not isinstance(value.get('anchors'),list):raise ValueError('Expected anchor labels')
        ids=[]
        for row in value['anchors']:
            if row['id'] not in anchors or not isinstance(row['label'],str) or not row['label'].strip():raise ValueError('Invalid source label')
            ids.append(row['id'])
        if len(ids)!=len(set(ids)):raise ValueError('Duplicate source label ID')
    def normalize(value):
        clean=[];records=[];seen=set()
        for row in value.get('anchors',[]):
            try:
                validate({'anchors':[row]})
                if row['id'] in seen:continue
                row=dict(row,label=re.sub(r'[\[\]|\r\n]',' ',row['label']).strip())
                clean.append(row);seen.add(row['id'])
            except (ValueError,KeyError,TypeError) as exc:records.append({'kind':'source_label','error':str(exc)})
        descriptors=[];expected={m['id'] for m in mentions}
        for row in value.get('mentions',[]):
            if isinstance(row,dict) and row.get('id') in expected and all(isinstance(row.get(k),str) for k in ('subject','metric','period','explanation')):
                descriptors.append(row)
        return {'anchors':clean,'mentions':descriptors},records
    return qwen_stage(output,'label-source-links',data,dict(config,retries=0),validate,'source-link-labels',normalizer=normalize)
