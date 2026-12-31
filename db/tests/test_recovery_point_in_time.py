"""Real WAL replay: restore a base backup to a timestamp before an unwanted transaction."""
from datetime import datetime, timezone
import os
from pathlib import Path
import subprocess
import sys
import time

import psycopg

from db.cluster import Cluster, EXE, free_port
from db.tests.test_recovery_restore import evidence


def test_postgres_point_in_time_recovery(tmp_path):
    started = time.monotonic()
    archive = tmp_path / 'wal'
    archive.mkdir()
    restored = tmp_path / 'restored'
    helper = Path(__file__).resolve().parents[2] / 'tools/recovery/wal_file.py'
    with Cluster(port=free_port(int(os.getenv('KALMEX_PG_PORT','55432')) + 70)) as source:
        # Configure only this test's cluster and restart only the process it created.
        source._run('pg_ctl','-D',str(source.data),'-m','fast','-w','stop')
        command = f'"{sys.executable}" "{helper}" archive "%p" "{archive}/%f"'
        with (source.data / 'postgresql.auto.conf').open('a',encoding='utf-8') as f:
            f.write("\nwal_level='replica'\narchive_mode='on'\narchive_command='" + command.replace('\\','/').replace("'","''") + "'\n")
        opts = f'-p {source.port} -c listen_addresses=127.0.0.1 -c fsync=on -c full_page_writes=on'
        r = subprocess.run([str(source.bin / ('pg_ctl'+EXE)), '-D', str(source.data), '-l',str(source.log),
                            '-o',opts,'-w','start'],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=60)
        assert r.returncode == 0, 'PITR source did not start'
        source.create_db('pitr')
        with psycopg.connect(source.dsn('pitr'),autocommit=True) as c:
            c.execute('create table recovery_probe(id integer primary key,value integer)')
            c.execute('insert into recovery_probe values(1,10)')
        r = subprocess.run([str(source.bin / ('pg_basebackup'+EXE)), '-h','127.0.0.1','-p',str(source.port),
                            '-U','postgres','-D',str(restored),'-X','stream','-c','fast'],capture_output=True,timeout=90)
        assert r.returncode == 0, 'base backup failed'
        with psycopg.connect(source.dsn('pitr'),autocommit=True) as c:
            c.execute('update recovery_probe set value=20 where id=1')
            target = c.execute('select clock_timestamp()').fetchone()[0]
            time.sleep(0.05)
            c.execute('update recovery_probe set value=999 where id=1')
            segment = c.execute('select pg_walfile_name(pg_current_wal_lsn())').fetchone()[0]
            c.execute('select pg_switch_wal()')
        deadline = time.monotonic()+60
        while not (archive / segment).exists() and time.monotonic()<deadline:
            time.sleep(0.2)
        assert (archive / segment).exists(), 'WAL not archived'
        restored_port = free_port(source.port+1)
        command = f'"{sys.executable}" "{helper}" restore "{archive}/%f" "%p"'
        with (restored / 'postgresql.auto.conf').open('a',encoding='utf-8') as f:
            f.write("\narchive_mode='off'\nrestore_command='" + command.replace('\\','/').replace("'","''") + "'\n"
                    "recovery_target_time='" + target.isoformat() + "'\nrecovery_target_action='promote'\n")
        (restored / 'recovery.signal').touch()
        launched = False
        try:
            r = subprocess.run([str(source.bin / ('pg_ctl'+EXE)),'-D',str(restored),'-l',str(tmp_path/'restore.log'),
                                '-o',f'-p {restored_port} -c listen_addresses=127.0.0.1','-w','start'],
                               stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=90)
            launched = r.returncode == 0
            assert launched, 'PITR target did not start'
            with psycopg.connect(f'postgresql://postgres@127.0.0.1:{restored_port}/pitr',autocommit=True) as c:
                deadline = time.monotonic()+60
                while c.execute('select pg_is_in_recovery()').fetchone()[0] and time.monotonic()<deadline:
                    time.sleep(0.2)
                assert c.execute('select pg_is_in_recovery()').fetchone()[0] is False
                assert c.execute('select value from recovery_probe where id=1').fetchone()[0] == 20
            elapsed = time.monotonic()-started
            assert elapsed < 14400
            evidence('pitr', {'base_value':10,'recovered_value':20,'unwanted_value_excluded':999,
                             'seconds':round(elapsed,3),'data_loss_at_selected_point_seconds':0,'passed':True})
        finally:
            # This directory and process belong exclusively to this test.
            if launched or (restored/'postmaster.pid').exists():
                subprocess.run([str(source.bin / ('pg_ctl'+EXE)),'-D',str(restored),'-m','immediate','-w','stop'],
                               capture_output=True,timeout=60)
