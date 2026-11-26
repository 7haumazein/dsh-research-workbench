"""Recompute annual growth from comparative issuer financial-statement columns."""
import re
from .source_check import period_key,metric_key,bind_item


def financial_growth(point, documents):
    if point.get('content_type')!='actual' or not re.search(r'同比|增速|增长率|yoy',point.get('metric',''),re.I):return None
    year=period_key(point.get('period',''))
    if not year or not re.fullmatch(r'20\d{2}',year):return None
    base=re.sub(r'同比增长率|同比增速|同比增长|增长率|增速|同比','',point['metric'])
    base=re.sub(r'20\d{2}年?', '', base)
    expected=metric_key(base)
    if expected not in ('revenue','total_operating_revenue','net_income_parent','net_income','operating_income'):return None
    candidates=[]
    for doc in documents:
        if doc.get('report_period')!=year or doc.get('identity_supported') is False or doc.get('source_kind') not in ('issuer_filing',None):continue
        for chunk in doc.get('chunks',[]):
            lines=chunk['text'].splitlines()
            for i,line in enumerate(lines):
                if metric_key(line)!=expected:continue
                nums=list(re.finditer(r'(?<![\d.])-?\d[\d,]*\.\d+(?![\d.])',line))
                if len(nums)<2:continue
                preceding='\n'.join(lines[max(0,i-8):i])
                header=next((s for s in reversed(lines[max(0,i-8):i]) if re.search(r'本期.*上年同期',s)),None)
                if not header:continue
                unit=re.search(r'单位\s*[:：]\s*(人民币)?\s*(亿元|万元|元)',preceding)
                if not unit:continue
                inputs=[]
                for n,period,label in zip(nums[:2],(year,str(int(year)-1)),('本期','上年同期')):
                    inputs.append(dict(source_id=doc['id'],chunk_id=chunk['id'],metric=base,period=period,period_quote=label,
                                       value_text=n[0],unit=unit[2],unit_quote=unit[0],quote=line))
                chunks={c['id']:{**c,'source_id':doc['id']} for c in doc['chunks']}
                try:bound=bind_item(point,{'derivation':{'operation':'growth_pct','inputs':inputs}},chunks,{doc['id']:doc})
                except (ValueError,KeyError,TypeError,ArithmeticError):continue
                if bound.get('status') in ('matched','difference','precision_limited'):candidates.append(bound)
    # Conflicting statements/versions must not be resolved by taking the first row.
    signatures={(b['derivation']['value'],tuple(e['source_value'] for e in b['evidence_inputs'])) for b in candidates}
    return candidates[0] if len(signatures)==1 else None


def saved_financial_growth(output, point, points):
    from .storage import read_json
    ids={p.get('source_check',{}).get('source_id') for p in points.values()
         if p.get('subject')==point.get('subject') and p.get('source_check',{}).get('status') in ('matched','precision_limited')}
    docs=[]
    for sid in ids-{None}:
        path=output/f'20-extraction/sources/{sid}.json'
        if path.exists():docs.append(read_json(path))
    return financial_growth(point,docs)
