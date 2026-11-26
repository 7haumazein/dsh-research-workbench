"""Launch a generated library through the OS, outside the embedded webview."""
import os
from pathlib import Path
from urllib.parse import urlencode


def open_library(path):
    root=Path(path).resolve()
    if not (root/'.research-library.json').is_file() or not (root/'首页.md').is_file():
        raise ValueError('知识库不存在或尚未生成首页，请等待处理完成')
    uri='obsidian://open?'+urlencode({'path':str(root/'首页.md')})
    if os.name!='nt':raise ValueError('此系统暂未配置 Obsidian 启动方式')
    try:os.startfile(uri)
    except OSError as exc:raise ValueError('无法启动 Obsidian，请先安装并打开一次 Obsidian') from exc
    return {'requested':True,'path':str(root)}
