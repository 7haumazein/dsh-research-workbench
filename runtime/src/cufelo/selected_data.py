"""Keep reader data focused; the extraction archive remains complete."""
import re
from .storage import read_json, write_json, write_text


def select_points(output):
    points={p.stem:read_json(p) for p in (output/'20-extraction/data-points').glob('D*.json')}
    analysis=output/'20-extraction/report-analysis.json'
    claims=read_json(analysis).get('candidate',{}).get('claims',[]) if analysis.exists() else []
    important=set()
    for c in claims:
        important.update(c.get('point_ids',[]))
        important.update(re.findall(r'\{\{(D\d+)\}\}',c.get('statement','')+' '+c.get('reasoning','')))
    errors=output/'20-extraction/reader-errors.json'
    confirmed={pid for r in read_json(errors).get('errors',[]) for pid in r.get('point_ids',[])[:1]} if errors.exists() else set()
    checks=output/'20-extraction/calculation-checks.json'
    calculations=read_json(checks) if checks.exists() else []
    def original(p):
        s=p.get('source_check') or {}
        entries=s.get('evidence_inputs') or [s]
        if s.get('status') not in ('matched','difference'):return False
        for e in entries:
            path=output/('20-extraction/sources/'+str(e.get('source_id',''))+'.json')
            if not e.get('quote') or not path.is_file():return False
            doc=read_json(path)
            if not doc.get('url') or not any(e['quote'] in c.get('text','') for c in doc.get('chunks',[])):return False
        return bool(entries)
    eligible={pid for pid,p in points.items() if original(p)}
    valid_calcs=[r for r in calculations if r.get('status') in ('matched','difference','precision_limited') and r.get('input_ids') and all(pid in points and points[pid].get('source_anchors') for pid in r['input_ids'])]
    eligible.update(r['result_id'] for r in valid_calcs if r.get('result_id') in points)
    selected=(important|confirmed)&eligible
    # A citation is not a verification badge. Preserve reader links to real report
    # evidence even when external verification is pending; keep the graph selective.
    index=output/'10-normalized/block-index.json'
    blocks={b['id']:b['text'] for b in read_json(index)} if index.exists() else {}
    def normalized(text):return re.sub(r'[\s*_]','',str(text))
    def report_evidence(p):
        quote=normalized(p.get('quote',''))
        if quote and any(quote in normalized(blocks.get(a,'')) for a in p.get('source_anchors',[])):return True
        fid=p.get('figure_id');card=output/f'20-extraction/cards/{fid}.json'
        if fid and card.is_file():
            image=(output/'00-source'/read_json(card)['image_path']).resolve()
            return image.is_relative_to((output/'00-source').resolve()) and image.is_file()
        return False
    linked={pid for pid in important if pid in points and report_evidence(points[pid])}
    # Calculation inputs are evidence dependencies, not extra summary recommendations.
    dependencies=set()
    while True:
        extra={pid for r in valid_calcs if r.get('result_id') in selected|linked|dependencies for pid in r['input_ids']}
        if extra<=selected|dependencies:break
        dependencies.update(extra)
    return {'selected':sorted(selected),'linked':sorted(linked),'dependencies':sorted(dependencies-selected-linked),'all_count':len(points)}


def compact_vault(output,vault):
    selection=select_points(output)
    keep=set(selection['selected'])|set(selection['linked'])|set(selection['dependencies'])
    generated={p.stem for p in (output/'20-extraction/data-points').glob('D*.json')}
    removed=generated-keep
    for folder in ('数据','来源'):
        for p in (vault/folder).glob('D*.*'):
            if p.stem in generated and re.fullmatch(r'D\d+',p.stem) and p.suffix in ('.md','.html') and p.stem not in keep:
                removed.add(p.stem);p.unlink()
    for page in vault.rglob('*.md'):
        text=page.read_text(encoding='utf-8')
        def link(m):
            return (m[2] or m[1]) if m[1] in removed else m[0]
        updated=re.sub(r'\[\[(?:数据|来源)/(D\d+)(?:\|([^\]]*))?\]\]',link,text)
        if updated!=text:write_text(page,updated)
    write_json(vault/'_meta/selected-data.json',selection)
    return selection
