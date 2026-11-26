"""Bound evidence survives narrative compression; no model-generated transcription."""
import html
import re
from pathlib import Path


def local_note(root, target):
    path=(root/target.split('#',1)[0]).resolve()
    if not path.is_relative_to(root.resolve()):return None
    if not path.is_file():path=Path(str(path)+'.md')
    return path if path.is_file() else None


def evidence_sections(root, sources):
    root=Path(root);lines=[];seen=set();filing_urls=set();original_links=[];shown_urls=set()
    blocks=[s.get('block',s.get('statement','')) for s in sources]
    for block in blocks:
        for line in block.splitlines():
            if line.startswith('财报依据：'):
                filing_urls.update(re.findall(r'\]\((https?://[^)]+)\)',line))
    for source,block in zip(sources,blocks):
        for match in re.finditer(r'!\[\[([^\]]+)\]\]',block):
            dest=match[1].split('|',1)[0]
            if dest in seen or not local_note(root,dest):continue
            seen.add(dest);lines.extend([match[0],''])
        for match in re.finditer(r'(?<!!)\[\[([^\]]+)\]\]',block+'\n'+source.get('charts','')):
            dest,_,label=match[1].partition('|')
            if dest in seen:continue
            note=local_note(root,dest)
            if note is None:continue
            text=note.read_text(encoding='utf-8-sig') if note.suffix=='.md' else ''
            if '/原文/' in dest:
                seen.add(dest);original_links.append(match[0])
            elif '/卡片/原图/' in dest:
                seen.add(dest)
                for image in re.finditer(r'!\[\[([^\]]+)\]\]',text):
                    image_dest=image[1].split('|',1)[0]
                    if image_dest not in seen and local_note(root,image_dest):
                        seen.add(image_dest);lines.extend([image[0],''])
                lines.extend([match[0],''])
            elif '/卡片/原表/' in dest:
                tables=re.findall(r'<table\b[^>]*>.*?</table>',text,re.S|re.I)
                if not tables:tables=['\n'.join(line for line in text.splitlines() if line.strip().startswith('|'))]
                tables=[table for table in tables if table.strip()]
                seen.add(dest)
                if not tables:lines.extend([match[0],'']);continue
                origin=next((line for line in text.splitlines() if line.startswith('研报出处：')),'')
                lines.extend(['<details><summary>'+html.escape(label or '查看原表')+'</summary>','',origin,'',*tables,'',match[0],'','</details>',''])
            elif '/数据/' in dest and filing_urls:
                if '### 数据来源' not in text:continue
                section=text.split('### 数据来源',1)[1].split('\n## ',1)[0].strip()
                urls=set(re.findall(r'\]\((https?://[^)]+)\)',section))
                if not urls.intersection(filing_urls) or not re.search(r'^>\s*\S',section,re.M):continue
                quote='\n'.join(line for line in section.splitlines() if line.startswith('>'))
                key=('filing',tuple(sorted(urls)),quote)
                if key in seen:continue
                seen.add(key);seen.add(dest)
                shown_urls.update(urls)
                heading=text.splitlines()[0].lstrip('# ')
                value=next((line for line in text.splitlines() if line.startswith('数值：')),'')
                context=next((line for line in text.splitlines() if line.startswith('对象：')),'')
                lines.extend(['**财报依据 · '+heading+'**','',context,'',value,'',section,'',match[0],''])
    for block in blocks:
        for line in block.splitlines():
            if line.startswith('财报依据：') and line not in seen and not set(re.findall(r'\]\((https?://[^)]+)\)',line))<=shown_urls:
                seen.add(line);lines.extend([line,''])
    if original_links:lines.extend(['研报原文：'+' · '.join(original_links),''])
    return lines
