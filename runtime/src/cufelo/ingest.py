"""Freeze source, retain existing block anchors, register figures and source tables."""
import re
import shutil
import tempfile
import uuid
from pathlib import Path
from html.parser import HTMLParser
from urllib.parse import unquote

from PIL import Image
import yaml

from .storage import digest, now, read_json, within, write_json, write_text

IMAGE = re.compile(r"!\[[^\]]*\]\(([^\s)]+)(?:\s+\"[^\"]*\")?\)|<img\b[^>]*src=[\"']([^\"']+)[\"'][^>]*>", re.I)


class TableParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows, self.row, self.cell = [], [], None
        self.spans = False

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self.row = []
        if tag in ("td", "th"):
            self.cell = []
            self.spans |= any(k in ("colspan", "rowspan") and v != "1" for k, v in attrs)

    def handle_data(self, data):
        if self.cell is not None:
            self.cell.append(data)

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self.cell is not None:
            self.row.append("".join(self.cell).strip())
            self.cell = None
        if tag == "tr":
            self.rows.append(self.row)


def blocks(text):
    # These upstream reports place anchors AFTER multi-paragraph blocks.
    pattern = re.compile(r"(?m)^\^(src-[\w-]+)\s*$")
    result, start = [], 0
    for m in pattern.finditer(text):
        result.append({"id": m[1], "text": text[start:m.start()].strip(), "start": start, "end": m.end()})
        start = m.end()
    if start < len(text):
        result.append({"id": "src-import-tail", "text": text[start:].strip(), "start": start, "end": len(text)})
    if len({b["id"] for b in result}) != len(result):
        raise ValueError("Duplicate source anchors")
    return result


def import_report(source, output_root, revision, output_name=None, current=False):
    source = source.resolve()
    text = (source / "report.md").read_text(encoding="utf-8-sig")
    metadata_path = source / "metadata.yaml"
    metadata = (yaml.safe_load(metadata_path.read_text(encoding="utf-8-sig")) or {}) if metadata_path.exists() else {}
    if not isinstance(metadata, dict):
        raise ValueError("metadata.yaml must contain an object")
    report_id = metadata.get("report_id", source.name)
    parent=within(output_root,output_name or report_id)
    output = within(parent, '当前结果' if current else revision)
    if output.exists():
        manifest = read_json(output / "00-source/import-manifest.json")
        if manifest["report_sha256"] != digest(text.encode()):
            raise ValueError("Input changed; use a new revision")
        if manifest.get('report_bytes_sha256') and manifest['report_bytes_sha256']!=digest((source/'report.md').read_bytes()):
            raise ValueError('Input bytes changed; use a new revision')
        if manifest['metadata']!=metadata:
            raise ValueError('Input metadata changed; use a new revision')
        for entry in manifest["assets"]:
            if digest(within(source, entry["path"]).read_bytes()) != entry["sha256"]:
                raise ValueError("Input image changed; use a new revision")
        return output
    index = blocks(text)
    figures, tables, assets, seen = [], [], [], {}
    for b in index:
        matches = list(IMAGE.finditer(b["text"]))
        for m in matches:
            relative = unquote(m[1] or m[2])
            path = within(source, relative)
            if relative in seen:
                seen[relative]["source_anchors"].append(b["id"])
                continue
            with Image.open(path) as image:
                width, height = image.size
            before = b["text"][:m.start()].strip().splitlines()
            caption = next((x.strip() for x in reversed(before) if x.strip() and not x.startswith("^")), "Untitled figure")
            source_lines = re.findall(r"(?im)^Source[^\n]*", b["text"])
            f = {"id": f"F{len(figures)+1:03}", "report_id": report_id, "revision_id": revision,
                 "image_path": relative, "image_sha256": digest(path.read_bytes()), "dimensions": [width, height],
                 "title": caption, "declared_source": "\n".join(source_lines) or "未声明",
                 "source_anchors": [b["id"]], "context": b["text"],
                 "nearby_context": text[max(0,b["start"]-1800):min(len(text),b["end"]+1800)],
                 "selection_status": "candidate", "parse_status": "unparsed", "review_status": "pending",
                 "vision_run_ids": [], "data_point_ids": []}
            figures.append(f)
            seen[relative] = f
            assets.append({"path": relative, "sha256": f["image_sha256"]})
        raw_tables = [(m.group(), "html") for m in re.finditer(r"<table\b.*?</table>", b["text"], re.S | re.I)]
        raw_tables += [(m.group(), "markdown") for m in re.finditer(r"(?m)^\|.*\n\|\s*:?-+.*(?:\n\|.*)*", b["text"])]
        for raw, medium in raw_tables:
            if medium == "html":
                parser = TableParser(); parser.feed(raw)
                rows, spans = parser.rows, parser.spans
            else:
                rows = [[c.strip() for c in line.strip().strip("|").split("|")] for line in raw.splitlines()]
                rows.pop(1); spans = False
            tables.append({"id": f"T{len(tables)+1:03}", "report_id": report_id, "revision_id": revision,
                           "medium": medium, "raw_table": raw, "rows": rows, "has_merged_cells": spans,
                           "source_anchor": b["id"], "review_status": "pending", "data_point_ids": [],
                           "cell_locations":[{"row":ri,"column":ci,"source_anchor":b["id"]} for ri,row in enumerate(rows) for ci,_ in enumerate(row)]})
    frozen = output / "00-source"
    frozen.mkdir(parents=True)
    shutil.copy2(source/'report.md',frozen/'report.md')
    if metadata_path.exists():
        shutil.copy2(metadata_path, frozen / "metadata.yaml")
    for a in assets:
        target = within(frozen, a["path"]); target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(within(source,a["path"]), target)
    write_json(frozen / "import-manifest.json", {"report_id": report_id, "revision_id": revision,
               "report_sha256": digest(text.encode()),"report_bytes_sha256":digest((source/'report.md').read_bytes()), "assets": assets, "metadata": metadata, "created_at": now()})
    normalized = text if "^src-import-tail" in text else text + "\n\n^src-import-tail\n"
    write_text(output / "10-normalized/report-with-anchors.md", normalized)
    write_json(output / "10-normalized/block-index.json", index)
    for card in figures + tables:
        write_json(output / f"20-extraction/cards/{card['id']}.json", card)
    write_json(output / "runs/import.json", {"stage": "import", "status": "success", "created_at": now(),
               "input_sha256": digest(text.encode()), "figures": len(figures), "tables": len(tables)})
    return output


def import_current_report(source,output_root):
    """One named current package per report; input replacement is staged before swap."""
    source=source.resolve();output_root=output_root.resolve()
    metadata_path=source/'metadata.yaml'
    metadata=(yaml.safe_load(metadata_path.read_text(encoding='utf-8-sig')) or {}) if metadata_path.exists() else {}
    if not isinstance(metadata,dict):raise ValueError('metadata.yaml must contain an object')
    report_id=metadata.get('report_id',source.name)
    name=source.name+'_处理结果'
    for path in output_root.glob('*/当前结果/00-source/import-manifest.json'):
        if read_json(path)['report_id']==report_id:name=path.parents[2].name;break
    target=within(output_root,name)/'当前结果'
    if not target.exists():
        candidates=[]
        for manifest_path in output_root.glob('*/*/00-source/import-manifest.json'):
            package=manifest_path.parents[1]
            page=package/'40-obsidian/精要.html'
            status_path=package/'runs/pipeline-latest.json'
            if not page.exists() or read_json(manifest_path)['report_id']!=report_id:continue
            if status_path.exists() and read_json(status_path).get('status')=='failed':continue
            candidates.append((page.stat().st_mtime_ns,package))
        if candidates:
            previous=max(candidates,key=lambda item:item[0])[1].resolve()
            if not previous.is_relative_to(output_root) or not target.resolve().is_relative_to(output_root):raise ValueError('Invalid current package path')
            target.parent.mkdir(parents=True,exist_ok=True)
            previous.rename(target)
            status_path=target/'runs/pipeline-latest.json'
            if status_path.exists():
                status=read_json(status_path)
                status.update(package=str(target),relocated_from=str(previous),relocated_at=now())
                write_json(status_path,status)
        else:return import_report(source,output_root,'current',name,current=True)
    try:return import_report(source,output_root,'current',name,current=True)
    except (ValueError,FileNotFoundError) as exc:
        if isinstance(exc,ValueError) and not str(exc).startswith('Input '):raise
    output_root.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.prepare-',dir=output_root) as directory:
        staging_root=Path(directory).resolve()
        if not staging_root.is_relative_to(output_root):raise ValueError('Invalid staging path')
        prepared=import_report(source,staging_root,'current',name,current=True)
        backup=within(target.parent,'.previous-'+uuid.uuid4().hex)
        if not target.resolve().is_relative_to(output_root):raise ValueError('Invalid current package path')
        target.rename(backup)
        try:prepared.rename(target)
        except OSError:
            backup.rename(target);raise
        if not backup.resolve().is_relative_to(output_root):raise ValueError('Invalid replaced package path')
        shutil.rmtree(backup)
    return target
