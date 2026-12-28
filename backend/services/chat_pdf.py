"""Offline PDF text and thumbnail. One process per upload isolates native failures and PDFium's global state.

A small packed file can unfold into hundreds of megabytes and seconds of work, so the process is ended at SECONDS and, where
the system can do it, at the memory a web page's process gets (services/apart.py). At most two read at a time, on threads
of their own: `inspect` waits without holding a thread that the rest of the server needs."""
import asyncio
import base64
import io
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

MIME = 'application/pdf'
ASK_AFTER = 10
MAX_PAGES = 100
MAX_TEXT = 60000
SECONDS = 20
READERS = ThreadPoolExecutor(max_workers=2, thread_name_prefix='pdf')


async def inspect(data: bytes, confirmed: bool) -> dict:
    return await asyncio.wrap_future(READERS.submit(_read, data, confirmed))


def inspect_pdf(data: bytes, confirmed: bool) -> dict:
    """The same for a caller that is on a thread already."""
    return READERS.submit(_read, data, confirmed).result()


def _read(data, confirmed):
    from services.apart import MEMORY
    try:
        result = subprocess.run([sys.executable, __file__, str(int(confirmed)), str(MEMORY)], input=data,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=SECONDS, check=True)
        return json.loads(result.stdout)
    except (OSError, subprocess.SubprocessError, ValueError):
        return {'error': 'pdf_invalid'}


def extract(data, confirmed):
    import pypdfium2 as pdf
    import pypdfium2.raw as raw

    if not data.startswith(b'%PDF-') or b'%%EOF' not in data[-1024:]:
        return {'error': 'pdf_invalid'}
    try:
        with pdf.PdfDocument(data) as doc:
            if raw.FPDF_GetSecurityHandlerRevision(doc) >= 0:
                return {'error': 'pdf_invalid'}
            count = len(doc)
            if not count:
                return {'error': 'pdf_invalid'}
            if count > MAX_PAGES:
                return {'error': 'pdf_limit'}
            if count > ASK_AFTER and not confirmed:
                return {'page_count': count, 'confirm': True}
            pages = []
            remaining = MAX_TEXT
            for index in range(count):
                page = doc[index]
                # What somebody filled into a form or wrote onto the page lies beside its text: put into the page, it is read and drawn.
                # Only where there is something: it takes the page's memory a second time (568 MB for 292 MB, Linux, 28 Dec 2026)
                if raw.FPDFPage_GetAnnotCount(page) > 0 and raw.FPDFPage_Flatten(page, raw.FLAT_NORMALDISPLAY) == raw.FLATTEN_SUCCESS:
                    page.close()
                    page = doc[index]
                layer = page.get_textpage()
                if layer.count_chars() > remaining:
                    return {'error': 'pdf_limit'}
                text = layer.get_text_bounded(errors='strict').replace('\r\n', '\n').strip()
                if not any(c.isalnum() for c in text) or '\ufffd' in text or '\x00' in text:
                    return {'error': 'pdf_scan'}
                remaining -= len(text)
                # Keep line breaks and spacing from PDFium. It does not expose table cells.
                pages.append({'text': text})
                if not index:
                    buffer = io.BytesIO()
                    bitmap = page.render(scale=160 / max(page.get_size()))
                    bitmap.to_pil().convert('RGB').save(buffer, 'JPEG', quality=80)
                    pages[0]['thumbnail'] = base64.b64encode(buffer.getvalue()).decode('ascii')
                page.close()
            return {'pages': pages}
    except (pdf.PdfiumError, ValueError, OSError, ArithmeticError):
        return {'error': 'pdf_invalid'}


if __name__ == '__main__':
    try:
        import resource
        resource.setrlimit(resource.RLIMIT_AS, (int(sys.argv[2]), int(sys.argv[2])))
    except (ImportError, IndexError):   # Windows; or started by hand, without the two values
        pass
    print(json.dumps(extract(sys.stdin.buffer.read(), sys.argv[1] == '1')))
