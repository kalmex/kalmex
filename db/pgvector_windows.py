"""Prepare PostgreSQL 16 with pgvector 0.8.0 on Windows for the database tests.

The pgserver package (db/requirements.txt) ships PostgreSQL 16.2 with pgvector 0.6.2, which is older
than the live database's pgvector (0.7 or newer: halfvec, sparsevec, binary_quantize and more; all
114 live pgvector functions are listed in db/live/pgvector-functions.txt). This script copies
pgserver's PostgreSQL into a folder of your choice and swaps in conda-forge's pgvector 0.8.0 build
for PostgreSQL 16 on win-64, checked against its published MD5. Then:

    python db/pgvector_windows.py C:/path/to/pg16-pgvector
    set KALMEX_PG_BIN=C:/path/to/pg16-pgvector/bin

and run the database tests (db/tests/test_pgvector.py then checks every live pgvector function).
Linux and macOS CI use a PostgreSQL with pgvector 0.8 from system packages or the supabase/postgres
image instead, also through KALMEX_PG_BIN. Needs `zstandard` (db/requirements.txt).
"""
from __future__ import annotations

import argparse
import hashlib
import io
import shutil
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
from pathlib import Path

URL = 'https://conda.anaconda.org/conda-forge/win-64/pgvector-0.8.0-h2466b09_1.conda'
MD5 = '05235688b8988caf027bbd1cd0cd6750'
INNER = 'pkg-pgvector-0.8.0-h2466b09_1.tar.zst'


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('target', help='new folder for the PostgreSQL copy (must not exist)')
    a = ap.parse_args(argv)
    target = Path(a.target)
    if target.exists():
        print(f'{target} already exists; choose a new folder')
        return 1
    import pgserver
    import zstandard
    source = Path(pgserver.__file__).parent / 'pginstall'
    with tempfile.TemporaryDirectory() as tmp:
        data = urllib.request.urlopen(URL, timeout=60).read()
        if hashlib.md5(data).hexdigest() != MD5:
            print('the downloaded pgvector package does not match its published checksum; nothing changed')
            return 1
        tar = zstandard.ZstdDecompressor().stream_reader(io.BytesIO(zipfile.ZipFile(io.BytesIO(data)).read(INNER)))
        with tarfile.open(fileobj=io.BytesIO(tar.read()), mode='r:') as t:
            t.extractall(tmp, filter='data')
        shutil.copytree(source, target)
        ext = target / 'share' / 'postgresql' / 'extension'
        for old in ext.glob('vector*'):
            old.unlink()
        for new in (Path(tmp) / 'Library' / 'share' / 'extension').glob('vector*'):
            shutil.copy2(new, ext / new.name)
        shutil.copy2(Path(tmp) / 'Library' / 'lib' / 'vector.dll', target / 'lib' / 'postgresql' / 'vector.dll')
    print(f'PostgreSQL 16 with pgvector 0.8.0 ready. Set KALMEX_PG_BIN={target / "bin"}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
