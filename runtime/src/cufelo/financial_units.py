"""Distinguish percentages from dimensionless financial multiples as printed."""
import re
from .storage import read_json, write_json


def printed_unit(metric, literal, default):
    if re.search(r'流动比率|速动比率|现金比率|市盈率|市净率|EV\s*/\s*EBITDA|current ratio|quick ratio',metric,re.I):
        return '%' if re.search(r'[%％]',literal) else '倍'
    return default


def normalize_units(output):
    for path in (output/'20-extraction/data-points').glob('D*.json'):
        p=read_json(path)
        unit=printed_unit(p['metric'],p.get('quote',''),p['unit'])
        if unit!=p['unit']:
            p['unit_normalization']={'previous':p['unit'],'basis':'原文比率未标百分号，按无量纲倍数保留'}
            p['unit']=unit;write_json(path,p)
