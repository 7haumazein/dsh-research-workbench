import hashlib
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(os.environ['CUFELO_PROJECT_ROOT']).resolve() if os.environ.get('CUFELO_PROJECT_ROOT') else Path(__file__).resolve().parents[2]


def project_path(value):
    path=Path(value)
    return path if path.is_absolute() else ROOT/path


def stored_path(value):
    path=project_path(value).resolve()
    return path.relative_to(ROOT).as_posix() if path.is_relative_to(ROOT) else str(path)


def cli_command(*args):
    return [sys.executable,'-m','cufelo.cli']+list(args)


def now():
    return datetime.now(timezone.utc).isoformat()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    temp.replace(path)


def write_text(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value, encoding="utf-8")


def safe_name(name):
    if not name or name in (".", "..") or any(c in name for c in ('/', '\\')):
        raise ValueError("Expected a file name, not a path")
    return name


def within(root, relative):
    path = (Path(root) / relative).resolve()
    if not path.is_relative_to(Path(root).resolve()):
        raise ValueError("Path escapes input package")
    return path
