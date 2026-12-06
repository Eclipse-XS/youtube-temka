import json
import os
import sqlite3
import time
from contextlib import closing

import pytest

from factory import cleanup,config,store
from factory.cleanup import sweep,remove_workspace


@pytest.fixture
def isolated_storage(tmp_path,monkeypatch):
    monkeypatch.setattr(config,'DATA',tmp_path)
    monkeypatch.setattr(config,'SCRATCH',tmp_path/'scratch')
    monkeypatch.setattr(config,'DB',tmp_path/'db.sqlite3')
    monkeypatch.setenv('FAILED_RETENTION_HOURS','72')


def test_retention_never_deletes_active_jobs(isolated_storage):
    running=store.create({'source':'upload:running.mp4'})
    store.claim('worker')
    failed=store.create({'source':'upload:failed.mp4'})
    claim=store.claim('worker2')
    store.update(failed['id'],claim['lease'],state='FAILED')
    old=time.time()-80*3600
    for job in (running,failed):
        root=config.SCRATCH/job['id']
        root.mkdir()
        path=root/'recovery.json'
        path.write_text('{}')
        os.utime(path,(old,old))
    with store.connect() as db:
        db.execute('UPDATE jobs SET seen=?',(old,))
    sweep()
    assert (config.SCRATCH/running['id']).is_dir()
    assert not (config.SCRATCH/failed['id']).exists()
    assert store.get(failed['id'])['result']['local_expired'] is True


@pytest.mark.parametrize(('state','result_key','name','kept'),[
    ('BLOCKED','outputs','clip-1.mp4',True),
    ('CANCELLED','previous_timeline_outputs','long.mp4',True),
    ('FAILED',None,'clip-1.mp4',True),
    ('FAILED',None,'proxy-clip-1.mp4',False),
])
def test_retention_preserves_completed_exports(isolated_storage,state,result_key,name,kept):
    now = time.time()
    old = now - 80 * 3600
    job = store.create({'source':'upload:test.mp4'})
    claim = store.claim('worker')
    result = {result_key:[{'name':name}]} if result_key else {}
    store.update(job['id'],claim['lease'],state=state,result=result)
    root = config.SCRATCH / job['id']
    root.mkdir()
    video = root / name
    video.write_bytes(b'preserved export')
    if not result_key:
        report = video.with_suffix('.validation.json')
        report.write_text(json.dumps({'validated':True}),encoding='utf-8')
        os.utime(report,(old,old))
    os.utime(video,(old,old))
    with store.connect() as db:
        db.execute('UPDATE jobs SET seen=? WHERE id=?',(old,job['id']))

    sweep(now)

    assert video.exists() is kept
    assert store.get(job['id'])['result'].get('local_expired',False) is not kept


def test_retention_holds_write_lock_during_removal(isolated_storage,monkeypatch):
    now = time.time()
    job = store.create({'source':'upload:failed.mp4'})
    claim = store.claim('worker')
    store.update(job['id'],claim['lease'],state='FAILED')
    root = config.SCRATCH / job['id']
    root.mkdir()
    with store.connect() as db:
        db.execute('UPDATE jobs SET seen=? WHERE id=?',(now - 80 * 3600,job['id']))

    def remove_during_retry(target):
        with closing(sqlite3.connect(config.DB,timeout=0)) as retry_db:
            with pytest.raises(sqlite3.OperationalError,match='locked'):
                retry_db.execute("UPDATE jobs SET state='QUEUED' WHERE id=?",(job['id'],))
        remove_workspace(target)

    monkeypatch.setattr(cleanup,'remove_workspace',remove_during_retry)
    sweep(now)

    assert store.retry(job['id'])
    assert store.get(job['id'])['state'] == 'QUEUED'


def test_cleanup_refuses_paths_outside_scratch(tmp_path,monkeypatch):
    monkeypatch.setattr(config,'SCRATCH',tmp_path/'scratch')
    elsewhere=tmp_path/'unrelated'
    elsewhere.mkdir()
    with pytest.raises(ValueError,match='Refusing cleanup'):
        remove_workspace(elsewhere)
    assert elsewhere.exists()
