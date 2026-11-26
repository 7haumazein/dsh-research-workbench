"""Local file selection and user-chosen Obsidian destination."""
import shutil
import subprocess
import sys
import uuid
import os
import base64
import threading
from pathlib import Path
from urllib.parse import unquote
from .storage import ROOT, read_json

_PICKER_LOCK = threading.Lock()


def windows_picker(kind):
    # Use a native STA dialog with an explicit foreground owner. A withdrawn
    # Tk root without a dialog parent can leave the picker behind the host.
    script = r'''
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Windows.Forms
$owner = New-Object System.Windows.Forms.Form
$owner.TopMost = $true
$owner.ShowInTaskbar = $false
$owner.Opacity = 0
$owner.Width = 1
$owner.Height = 1
$owner.StartPosition = 'CenterScreen'
$dialog = $null
try {
    if ($env:RESEARCH_PICKER_KIND -eq 'output') {
        $dialog = New-Object System.Windows.Forms.FolderBrowserDialog
        $dialog.Description = '选择知识库保存位置或已有知识库文件夹'
        $dialog.ShowNewFolderButton = $true
    } else {
        $dialog = New-Object System.Windows.Forms.OpenFileDialog
        $dialog.Title = '选择研报文件'
        $dialog.CheckFileExists = $true
        if ($env:RESEARCH_PICKER_KIND -eq 'pdf') { $dialog.Filter = 'PDF (*.pdf)|*.pdf' }
        else { $dialog.Filter = 'Markdown (*.md)|*.md|所有文件 (*.*)|*.*' }
    }
    $owner.Show()
    $owner.Activate()
    $owner.BringToFront()
    [System.Windows.Forms.Application]::DoEvents()
    if ($dialog.ShowDialog($owner) -eq [System.Windows.Forms.DialogResult]::OK) {
        $selected = if ($env:RESEARCH_PICKER_KIND -eq 'output') { $dialog.SelectedPath } else { $dialog.FileName }
        [Console]::Write([Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($selected)))
    }
} finally {
    if ($dialog) { $dialog.Dispose() }
    $owner.Close()
    $owner.Dispose()
}
'''
    encoded=base64.b64encode(script.encode('utf-16-le')).decode('ascii')
    shell=Path(os.environ.get('SystemRoot','C:/Windows'))/'System32/WindowsPowerShell/v1.0/powershell.exe'
    result=subprocess.run([str(shell),'-NoProfile','-STA','-EncodedCommand',encoded],capture_output=True,
        env={**os.environ,'RESEARCH_PICKER_KIND':kind},creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    if result.returncode:raise ValueError('系统选择窗口启动失败，请直接填写路径后重试')
    return base64.b64decode(result.stdout.strip()).decode('utf-8') if result.stdout.strip() else ''


def choose(kind):
    if kind not in ('md', 'pdf', 'output'):
        raise ValueError('未知选择类型')
    if not _PICKER_LOCK.acquire(blocking=False):raise ValueError('已有选择窗口打开，请先选择或取消')
    try:return _choose(kind)
    finally:_PICKER_LOCK.release()


def _choose(kind):
    if os.name=='nt':return windows_picker(kind)
    action = "filedialog.askopenfilename(parent=r,title='选择解析后的研报',filetypes=[('Markdown','*.md'),('所有文件','*.*')])" if kind == 'md' else "filedialog.askdirectory(parent=r,title='选择 Obsidian 成果保存文件夹')"
    if kind == 'pdf': action = "filedialog.askopenfilename(parent=r,title='选择PDF研报',filetypes=[('PDF','*.pdf')])"
    script = "import tkinter as tk; from tkinter import filedialog; r=tk.Tk(); r.withdraw(); r.attributes('-topmost',True); p=" + action + "; print(p); r.destroy()"
    result = subprocess.run([sys.executable, '-c', script], capture_output=True, encoding='utf-8',
        env={**__import__('os').environ, 'PYTHONIOENCODING':'utf-8'}, creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    if result.returncode:
        raise ValueError('无法打开选择窗口，请直接填写路径')
    return result.stdout.strip()


def stage_md(path, destination):
    from .ingest import IMAGE
    source = Path(path).resolve()
    if not source.is_file(): raise ValueError('请选择已有 Markdown 文件')
    destination.mkdir(parents=True)
    text = source.read_text(encoding='utf-8-sig')
    (destination/'report.md').write_text(text, encoding='utf-8')
    for match in IMAGE.finditer(text):
        relative = unquote(match[1] or match[2])
        original = (source.parent/relative).resolve()
        target = (destination/relative).resolve()
        if not original.is_relative_to(source.parent) or not target.is_relative_to(destination):
            raise ValueError('图片引用超出研报文件夹，请将附件与研报放在一起')
        if not original.is_file(): raise ValueError('缺少研报图片：'+relative)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(original,target)
    return destination


def process_selected(md_path, output_dir):
    from .knowledge_increment import process_library
    return process_library({'input_kind':'md','input_path':md_path,'output_dir':output_dir,'topic':Path(md_path).stem,'mode':'new'})
