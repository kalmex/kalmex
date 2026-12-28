"""Text PDFs use chat attachments and document sources with no vision calls."""
import asyncio
import subprocess
import threading
import time
import zlib
from concurrent.futures import ThreadPoolExecutor

import pytest

from services import chat_pictures as pictures
from tests.test_chat_pictures_routes import api  # noqa: F401
from tests.pictures_fakes import FakeDb, new_id
from tests.test_chat_pictures_routes import url


def invoice(count=1, blank=False):
    lines = ['Invoice 20417', 'Beans 12 kg 312.00', 'Filters 4 box 48.50', 'Total due 360.50']
    stream = ('BT /F 14 Tf 40 700 Td ' + ' '.join(f'({s}) Tj 0 -25 Td' for s in lines) + ' ET').encode()
    if blank:
        stream = b''
    objects = [b'<</Type/Catalog/Pages 2 0 R>>',
               f"<</Type/Pages/Count {count}/Kids [".encode() + b''.join(
                   f'{i+5} 0 R '.encode() for i in range(count)) + b']>>',
               b'<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>',
               b'<</Length %d>>\nstream\n' % len(stream) + stream + b'\nendstream']
    objects += [b'<</Type/Page/Parent 2 0 R/MediaBox[0 0 600 800]/Resources<</Font<</F 3 0 R>>>>/Contents 4 0 R>>'] * count
    body = b'%PDF-1.4\n'
    offsets = b'0000000000 65535 f \n'
    for n, obj in enumerate(objects, 1):
        offsets += b'%010d 00000 n \n' % len(body)
        body += b'%d 0 obj\n' % n + obj + b'\nendobj\n'
    size = len(objects) + 1
    return (body + b'xref\n0 %d\n' % size + offsets +
            b'trailer\n<</Size %d/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF\n' % (size, len(body)))


def test_consent_before_read_and_scoped_storage(api):
    client, db, started = api
    cid = new_id()
    path = url(cid) + '?name=invoice.pdf'
    data = invoice(30)
    ask = client.post(path, content=data)
    assert ask.status_code == 202 and ask.json() == {'page_count': 30, 'confirm': True}
    assert not db.files and not started
    sent = client.post(path + '&confirmed=true', content=data)
    assert sent.status_code == 201 and not started
    view = sent.json()
    assert view['thumbnail'] and view['page_count'] == 30 and 'pages' not in view
    assert len(db.tables[pictures.TABLE][0]['pages']) == 30
    pid = view['id']
    assert client.get(url(cid, '/' + pid)).content == data
    assert client.get(url(new_id(), '/' + pid)).status_code == 404
    with pytest.raises(pictures.Refused):
        pictures.bind(db, 'other', cid, new_id(), [pid])
    assert client.delete(url(cid, '/' + pid)).status_code == 204


@pytest.mark.parametrize('data,code', [(b'%PDF-1.4 broken', 'pdf_invalid'), (invoice(blank=True), 'pdf_scan'),
                                       (invoice(101), 'pdf_limit')])
def test_unreadable(api, data, code):
    client, db, started = api
    response = client.post(url(new_id()) + '?name=file.pdf', content=data)
    assert response.json()['code'] == code and not started and not db.files


def packed(marks):
    """One page whose drawing unfolds from a few kilobytes: about 280 MB of memory for a million marks."""
    stream = zlib.compress(b'BT /F 14 Tf 40 700 Td (Invoice 20417) Tj ET ' + b'0 0 m 9 9 l S ' * marks, 9)
    page = invoice()
    old = page[page.index(b'<</Length'):page.index(b'endstream')]
    return page.replace(old, b'<</Length %d/Filter/FlateDecode>>\nstream\n' % len(stream) + stream + b'\n')


def test_a_small_file_that_unfolds_is_ended_at_the_memory_a_web_page_gets(monkeypatch):
    pytest.importorskip('resource', reason='this system sets no memory limit for a process')
    from services import apart, chat_pdf
    data = packed(2_000_000)
    assert len(data) < 60_000
    assert chat_pdf.inspect_pdf(data, False).get('pages')                # inside the limit it is read
    monkeypatch.setattr(apart, 'MEMORY', 400 << 20)
    assert chat_pdf.inspect_pdf(data, False) == {'error': 'pdf_invalid'}
    assert chat_pdf.inspect_pdf(invoice(), False).get('pages')           # an ordinary one fits in much less


def test_two_pdfs_are_read_at_a_time_and_the_servers_own_threads_stay_free(monkeypatch):
    from services import apart, chat_pdf
    running, most, seen, lock = 0, 0, [], threading.Lock()
    real = subprocess.run

    def counted(command, **kw):
        nonlocal running, most
        with lock:
            running, most = running + 1, max(most, running + 1)
        seen.append(command[-1])
        try:
            return real(command, **kw)
        finally:
            with lock:
                running -= 1
    monkeypatch.setattr(chat_pdf.subprocess, 'run', counted)

    async def go():
        loop = asyncio.get_running_loop()
        loop.set_default_executor(ThreadPoolExecutor(1))                  # the server's own threads: one is enough
        db = FakeDb()
        reads = [asyncio.create_task(pictures.upload(db, 'b1', f'c{i}', 'a.pdf', packed(200_000))) for i in range(5)]
        await asyncio.sleep(0.2)
        started = time.monotonic()
        await asyncio.to_thread(int)
        waited, busy = time.monotonic() - started, not any(r.done() for r in reads)
        return waited, busy, await asyncio.gather(*reads)
    waited, busy, rows = asyncio.run(go())
    assert busy and waited < 0.2 and most == 2
    assert len(rows) == 5 and all(r['page_count'] == 1 for r in rows) and set(seen) == {str(apart.MEMORY)}


def form(value='7,450 GBP', note='Paid in cash'):
    """A page with a filled field and a note written onto it: both lie beside the page's own text, each with its picture (/AP)."""
    font = b'<< /Font << /F1 5 0 R >> >>'

    def drawn(text):
        body = b'BT /F1 12 Tf 2 4 Td (' + text.encode() + b') Tj ET'
        return b'<< /Type /XObject /Subtype /Form /BBox [0 0 200 20] /Resources ' + font + b' /Length %d >>\nstream\n' % len(body) + body + b'\nendstream'
    page = b'BT /F1 12 Tf 72 700 Td (Offer for the gate, price agreed:) Tj ET'
    parts = [b'<< /Type /Catalog /Pages 2 0 R /AcroForm << /Fields [6 0 R] >> >>', b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
             b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources ' + font + b' /Contents 4 0 R /Annots [6 0 R 8 0 R] >>',
             b'<< /Length %d >>\nstream\n' % len(page) + page + b'\nendstream', b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',
             b'<< /Type /Annot /Subtype /Widget /FT /Tx /T (price) /V (' + value.encode() + b') /F 4 /Rect [72 660 272 680] /AP << /N 7 0 R >> >>', drawn(value),
             b'<< /Type /Annot /Subtype /FreeText /Contents (' + note.encode() + b') /F 4 /Rect [72 620 272 640] /AP << /N 9 0 R >> >>', drawn(note)]
    out, at = b'%PDF-1.7\n', []
    for n, part in enumerate(parts, 1):
        at.append(len(out))
        out += b'%d 0 obj\n' % n + part + b'\nendobj\n'
    start = len(out)
    return out + b'xref\n0 %d\n0000000000 65535 f \n' % (len(parts) + 1) + b''.join(b'%010d 00000 n \n' % x for x in at) + (
        b'trailer << /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF' % (len(parts) + 1, start))


def test_what_was_filled_into_a_form_and_written_onto_a_page_is_read():
    from services import chat_pdf
    page, = chat_pdf.extract(form(), False)['pages']
    assert 'price agreed' in page['text'] and '7,450 GBP' in page['text'] and 'Paid in cash' in page['text'] and page['thumbnail']
