"""Replace the selected error summary while preserving the full reading page."""
import argparse
import re
from pathlib import Path

from .storage import read_json, write_json, write_text
from .reader_errors import error_summary
from .reader import browser_pages


def export_error_home(output, point_ids):
    output=Path(output)
    vault=output/'40-obsidian'
    points={pid:read_json(output/f'20-extraction/data-points/{pid}.json') for pid in point_ids}
    records=read_json(output/'20-extraction/reader-errors.json')['errors']
    selected=[]
    for pid in point_ids:
        row=next(r for r in records if pid in r['point_ids'])
        selected.append(dict(row,point_ids=[pid]))
        # The existing data page contains the saved evidence and calculation inputs.
        if not (vault/f'数据/{pid}.md').is_file():raise FileNotFoundError(pid)
    home=vault/'首页.md'
    backup=vault/'_meta/error-showcase/首页原内容.txt'
    if home.exists() and not backup.exists():write_text(backup,home.read_text(encoding='utf8'))
    body=home.read_text(encoding='utf8')
    summary=error_summary(selected,points).strip()+'\n\n'
    section=re.search(r'^## 错误汇总\s*\n.*?(?=^## |\Z)',body,re.M|re.S)
    if section:
        body=body[:section.start()]+summary+body[section.end():]
    else:
        heading=re.search(r'^## ',body,re.M)
        position=heading.start() if heading else len(body)
        body=body[:position].rstrip()+'\n\n'+summary+body[position:]
    write_text(home,body)
    browser_pages(vault,notes=[home])
    write_json(vault/'_meta/error-showcase/selection.json',{
        'point_ids':point_ids,'errors':selected,'content_origin':'saved_verification_records',
        'purpose':'user_selected_demonstration','new_model_requests':0})
    return home


if __name__=='__main__':
    parser=argparse.ArgumentParser(description='仅更新首页指定错误汇总，保留完整正文与后台核验结果。')
    parser.add_argument('package',type=Path)
    parser.add_argument('point_ids',nargs='+')
    args=parser.parse_args()
    print(export_error_home(args.package,args.point_ids))
