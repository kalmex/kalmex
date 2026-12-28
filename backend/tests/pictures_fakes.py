"""A small stand-in for the database client and its file store, for the tests of the chat's pictures.

It keeps tables as lists of rows and answers the calls services/chat_pictures.py makes (select, insert, update, eq, in_,
is_, like, overlaps, order, limit) and the bucket's upload and download. Rights are not the fake's job: the database tests
hold the row rules; here the code's own checks (business, chat, person) are what is proven.
"""
from __future__ import annotations

import io
import uuid
from types import SimpleNamespace

from PIL import Image


def jpeg(size=(64, 48), color=(200, 30, 30), exif_orientation=None, gps=False) -> bytes:
    im = Image.new('RGB', size, color)
    out = io.BytesIO()
    kw = {}
    if exif_orientation or gps:
        exif = Image.Exif()
        if exif_orientation:
            exif[0x0112] = exif_orientation
        if gps:
            exif[0x010F] = 'PhoneMaker'
            gp = exif.get_ifd(0x8825)
            gp[1], gp[2], gp[3], gp[4] = 'N', (32.0, 5.0, 1.0), 'E', (34.0, 46.0, 1.0)
        kw['exif'] = exif
    im.save(out, 'JPEG', **kw)
    return out.getvalue()


def png(size=(32, 32), color=(10, 120, 10)) -> bytes:
    out = io.BytesIO()
    Image.new('RGB', size, color).save(out, 'PNG')
    return out.getvalue()


class Query:
    def __init__(self, db, name):
        self.db, self.name, self.rows = db, name, db.tables.setdefault(name, [])
        self.filters, self.op, self.payload, self.order_by, self.cap = [], 'select', None, None, None

    def select(self, *_):
        return self

    def insert(self, row):
        self.op, self.payload = 'insert', row
        return self

    def update(self, values):
        self.op, self.payload = 'update', values
        return self

    def eq(self, col, val):
        self.filters.append(lambda r: str(r.get(col)) == str(val))
        return self

    def neq(self, col, val):
        self.filters.append(lambda r: str(r.get(col)) != str(val))
        return self

    def in_(self, col, vals):
        wanted = {str(v) for v in vals}
        self.filters.append(lambda r: str(r.get(col)) in wanted)
        return self

    def is_(self, col, val):
        self.filters.append(lambda r: (r.get(col) is None) == (val == 'null'))
        return self

    def like(self, col, pattern):
        head = pattern.rstrip('%')
        self.filters.append(lambda r: str(r.get(col) or '').startswith(head))
        return self

    def overlaps(self, col, vals):
        wanted = {str(v) for v in vals}
        self.filters.append(lambda r: bool(wanted & {str(x) for x in r.get(col) or ()}))
        return self

    def order(self, col, desc=False):
        self.order_by = (col, desc)
        return self

    def limit(self, n):
        self.cap = n
        return self

    def execute(self):
        if self.op == 'insert':
            row = {'request_ids': [], 'deleted_at': None, 'created_at': f'2026-12-17T10:00:{len(self.rows):02d}', **self.payload}
            if self.name == 'kalmex_conversation_sources':
                for other in self.rows:
                    if (other['user_id'], other['conversation_id'], other['sha256']) == (
                            row['user_id'], row['conversation_id'], row['sha256']):
                        raise RuntimeError('duplicate key value violates unique constraint')
            self.rows.append(row)
            return SimpleNamespace(data=[row])
        hit = [r for r in self.rows if all(f(r) for f in self.filters)]
        if self.op == 'update':
            if 'deleted_at' in (self.payload or {}) and self.name == 'kalmex_conversation_sources':
                raise RuntimeError('use the recovery action')
            for r in hit:
                r.update(self.payload)
            return SimpleNamespace(data=hit)
        if self.order_by:
            hit = sorted(hit, key=lambda r: str(r.get(self.order_by[0])), reverse=self.order_by[1])
        return SimpleNamespace(data=hit[:self.cap] if self.cap else list(hit))


class Bucket:
    def __init__(self, db, name):
        self.db, self.name = db, name

    def upload(self, path, data, options=None):
        self.db.files[(self.name, path)] = bytes(data)

    def download(self, path):
        if (self.name, path) not in self.db.files:
            raise FileNotFoundError(path)
        return self.db.files[(self.name, path)]

    def remove(self, paths):
        for p in paths:
            self.db.files.pop((self.name, p), None)


class FakeDb:
    def __init__(self):
        self.tables: dict[str, list[dict]] = {}
        self.files: dict[tuple, bytes] = {}
        self.storage = SimpleNamespace(from_=lambda bucket: Bucket(self, bucket))

    def table(self, name):
        return Query(self, name)

    def rpc(self, name, args):
        """The recovery action: the only way a person's client deletes a document (the table's trigger refuses a plain
        write of deleted_at for role authenticated, as the real database does)."""
        db = self

        class Call:
            def execute(self):
                assert name == 'kalmex_recover_document', name
                for r in db.tables.get('kalmex_conversation_sources', []):
                    if str(r['id']) == str(args['p_document']) and str(r['user_id']) == str(args['p_user']):
                        r['deleted_at'] = None if args.get('p_restore') else '2026-12-17T10:00:00+00:00'
                        return SimpleNamespace(data=None)
                raise RuntimeError('not found in this business')
        return Call()


def new_id() -> str:
    return str(uuid.uuid4())
