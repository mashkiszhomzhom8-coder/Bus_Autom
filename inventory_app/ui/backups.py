"""Portable, consistent SQLite backups with catalog images."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4
import json
import re
import shutil
import sqlite3
import time
from contextlib import closing

from .photos import photo_root, resolve_photo

LIMITS = {'automatic': 14, 'before-season': 10}
KINDS = {*LIMITS, 'manual'}


def backup_root(path):
    path = Path(path).resolve()
    return path.parent / 'backups' / path.name


def list_backups(path):
    root = backup_root(path)
    entries = []
    for folder in root.iterdir() if root.is_dir() else ():
        if not folder.is_dir() or folder.is_symlink() or folder.name.startswith('.'):
            continue
        try:
            meta = json.loads((folder / 'backup.json').read_text(encoding='utf-8'))
            if not (folder / 'inventory.db').is_file() or meta['kind'] not in KINDS:
                continue
            stamp = datetime.fromisoformat(meta['created_at'])
            if stamp.tzinfo is None:
                continue
            entries.append(dict(meta, folder=folder, stamp=stamp))
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return sorted(entries, key=lambda x: x['stamp'], reverse=True)


def automatic_due(path, *, now=None):
    now = now or datetime.now(timezone.utc)
    latest = next((b for b in list_backups(path) if b['kind'] == 'automatic'), None)
    return latest is None or now - latest['stamp'] >= timedelta(hours=24)


def _photo_references(conn):
    refs = set()
    if 'photo_path' in {r[1] for r in conn.execute('PRAGMA table_info(products)')}:
        refs.update(r[0] for r in conn.execute('SELECT DISTINCT photo_path FROM products WHERE photo_path IS NOT NULL'))
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='season_archives'").fetchone():
        for (snapshot,) in conn.execute('SELECT snapshot FROM season_archives'):
            refs.update(p.get('photo_path') for p in json.loads(snapshot)['products'])
    return sorted(p for p in refs if p)


def create_backup(path, kind='manual'):
    if kind not in KINDS:
        raise ValueError('Неизвестный тип резервной копии')
    path = Path(path).resolve()
    if not path.is_file():
        raise FileNotFoundError(f'База не найдена: {path}')
    root = backup_root(path)
    root.mkdir(parents=True, exist_ok=True)
    created = datetime.now(timezone.utc)
    name = f'{created:%Y%m%dT%H%M%S%fZ}-{kind}-{uuid4().hex[:8]}'
    deadline = time.monotonic() + 30

    def progress(status, remaining, total):
        if time.monotonic() > deadline:
            raise TimeoutError('Не удалось создать копию SQLite за 30 секунд')

    with TemporaryDirectory(prefix='.pending-', dir=root) as temp:
        folder = Path(temp)
        copied_db = folder / 'inventory.db'
        with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=1)) as source, \
             closing(sqlite3.connect(copied_db)) as target:
            source.backup(target, pages=128, progress=progress, sleep=0.1)
            target.execute('PRAGMA journal_mode=DELETE')
            if target.execute('PRAGMA integrity_check').fetchall() != [('ok',)]:
                raise ValueError('Проверка целостности резервной копии не пройдена')
            refs = _photo_references(target)

        missing = []
        copied = set()
        for ref in refs:
            resolved = resolve_photo(path, ref)
            if resolved is None:
                missing.append(ref)
                continue
            source_photo, _ = resolved
            relative = source_photo.relative_to(photo_root(path).resolve())
            target_photo = photo_root(copied_db) / relative
            if relative not in copied:
                target_photo.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source_photo, target_photo)
                copied.add(relative)
        meta = {'created_at': created.isoformat(), 'kind': kind, 'photos': len(copied), 'missing_photos': missing}
        (folder / 'backup.json').write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding='utf-8')
        result = root / name
        folder.rename(result)

    # Prune only our completed backups of the same automatic category.
    # Manual copies are retained until the owner removes them.
    if kind in LIMITS:
        entries = [b for b in list_backups(path) if b['kind'] == kind]
        for old in entries[LIMITS[kind]:]:
            # Never delete arbitrary directories even if they contain similar metadata.
            if re.fullmatch(r'\d{8}T\d{12}Z-' + kind + r'-[0-9a-f]{8}', old['folder'].name):
                try:
                    shutil.rmtree(old['folder'])
                except OSError:
                    pass  # the new verified backup remains available
    return result
