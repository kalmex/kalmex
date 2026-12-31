"""Retention applies to both snapshot copies and complete base/WAL generations."""
from datetime import datetime, timedelta, timezone
import json
import pytest
from tools.recovery.retention import prune
from db.tests.test_recovery_restore import evidence


def generation(root,name,when,kind='snapshot'):
    folder=root/name
    folder.mkdir(parents=True)
    (folder/'manifest.json').write_text(json.dumps({'version':1,'captured_at':when.isoformat(),'kind':kind}))
    if kind=='pitr':
        (folder/'base').mkdir(); (folder/'wal').mkdir()
        (folder/'wal'/'segment').write_bytes(b'erased item')
    else: (folder/'database.dump').write_bytes(b'erased item')
    return folder


def test_retention_deletes_every_expired_copy_and_wal_generation(tmp_path):
    now=datetime.now(timezone.utc)
    for root in (tmp_path/'primary',tmp_path/'outside'):
        old=generation(root,'old',now-timedelta(days=61))
        edge=generation(root,'edge',now-timedelta(days=60),'pitr')
        fresh=generation(root,'fresh',now-timedelta(days=59,hours=23))
        assert prune(root,now=now)['expired']==2
        assert old.exists() and edge.exists()
        result=prune(root,apply=True,now=now)
        assert result['deleted']==2 and result['kept']==1
        assert not old.exists() and not edge.exists() and fresh.exists()
    evidence('fix-retention',{'days':60,'copies':2,'expired_generations_deleted':4,'fresh_generations_kept':2,'passed':True})


def test_retention_does_not_keep_an_expired_last_backup(tmp_path):
    now=datetime.now(timezone.utc)
    old=generation(tmp_path,'only',now-timedelta(days=61))
    result=prune(tmp_path,apply=True,now=now)
    assert result['deleted']==1 and not result['backup_available'] and not old.exists()


def test_retention_validates_all_targets_before_deleting(tmp_path):
    now=datetime.now(timezone.utc)
    old=generation(tmp_path,'old',now-timedelta(days=61))
    (tmp_path/'unmanaged').mkdir()
    with pytest.raises((ValueError,FileNotFoundError)):
        prune(tmp_path,apply=True,now=now)
    assert old.exists()
