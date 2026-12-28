"""Container health: a recent worker heartbeat, without printing database details."""
import argparse
import os
import sys
import psycopg


def healthy():
    try:
        with psycopg.connect(os.environ['KALMEX_DATABASE_URL'], connect_timeout=3) as conn:
            return bool(conn.execute('select public.kalmex_worker_status()').fetchone()[0])
    except Exception:
        return False


if __name__ == '__main__':
    argparse.ArgumentParser(description='Check for a recent worker heartbeat.').parse_args()
    sys.exit(0 if healthy() else 1)
