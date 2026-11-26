"""Bundled PDF converter adapter. Preserves the existing MD import contract."""
import os
import subprocess
import threading
from pathlib import Path
from .storage import ROOT

_LOCK = threading.Lock()

def executable():
    return ROOT / 'workspace/components/pdf-converter/pdf-converter.exe'

def convert(pdf, output):
    pdf, output = Path(pdf).resolve(), Path(output).resolve()
    if not executable().is_file():
        raise ValueError('未安装完整PDF转换组件')
    if not pdf.is_file():
        raise ValueError('PDF文件不存在')
    output.parent.mkdir(parents=True, exist_ok=True)
    with _LOCK:
        result = subprocess.run([str(executable()), '--input', str(pdf), '--output', str(output)],
            cwd=executable().parent, capture_output=True,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    log = result.stderr.decode('utf-8', errors='replace')
    if result.returncode:
        reasons=[line.strip() for line in log.splitlines() if line.strip().startswith('pdf-converter: ')]
        raise RuntimeError(reasons[-1] if reasons else (log[-4000:] or f'转换失败，退出码 {result.returncode}'))
    if not (output / 'report.md').is_file():
        raise RuntimeError('转换组件未交付 report.md')
    return output
