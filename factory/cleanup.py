"""Expire temporary workspaces without removing durable local exports."""
import json
import os
import re
import shutil
import time
from . import config,store


def remove_workspace(target):
    if target.is_symlink() or target.resolve().parent != config.SCRATCH.resolve() or not re.fullmatch('[a-f0-9]{32}',target.name):
        raise ValueError('Refusing cleanup outside a verified job scratch directory')
    shutil.rmtree(target)


def has_local_exports(target, result):
    if result.get('outputs') or result.get('previous_timeline_outputs'):
        return True
    # A validated render can exist before its first database update.
    for report in target.glob('*.validation.json'):
        if report.name.startswith('proxy-') or report.is_symlink():
            continue
        video = target / (report.name.removesuffix('.validation.json') + '.mp4')
        if video.is_symlink() or not video.is_file():
            continue
        try:
            validation = json.loads(report.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            # Leave an unconfirmed export for recovery instead of deleting it.
            return True
        if isinstance(validation, dict) and validation.get('validated') is True:
            return True
    return False


def sweep(now=None):
    now=now or time.time()
    retention=max(3600,float(os.environ.get('FAILED_RETENTION_HOURS','72'))*3600)
    with store.connect() as db:
        # Keep a retry or worker claim from reviving a workspace during removal.
        db.execute('BEGIN IMMEDIATE')
        rows=db.execute("SELECT id,result FROM jobs WHERE lease IS NULL AND state IN ('FAILED','BLOCKED','CANCELLED') AND coalesce(seen,created)<?",(now-retention,)).fetchall()
        for row in rows:
            if not re.fullmatch('[a-f0-9]{32}',row['id']):
                continue
            target=config.SCRATCH/row['id']
            if target.is_dir() and not target.is_symlink():
                # Resolve and verify the boundary before recursive deletion.
                if target.resolve().parent != config.SCRATCH.resolve():
                    continue
                result = json.loads(row['result'])
                if has_local_exports(target, result):
                    continue
                # Fresh files mean a process still touched recovery data.
                if any(p.stat().st_mtime>now-retention for p in target.rglob('*') if p.is_file()):
                    continue
                remove_workspace(target)
                result['local_expired']=True
                db.execute('UPDATE jobs SET result=? WHERE id=?',(json.dumps(result),row['id']))
        referenced=set()
        for row in db.execute('SELECT request FROM jobs'):
            request=json.loads(row['request'])
            referenced.add(request['source'])
            referenced.update(item['source'] for item in request.get('sources',[]))
        for path in (config.SCRATCH/'uploads').glob('*'):
            if path.is_file() and not path.is_symlink() and 'upload:'+path.name not in referenced and path.stat().st_mtime<now-retention:
                path.unlink()
    from .retention import settings,cleanup
    if settings()['enabled']:cleanup(dry_run=False)
