"""The shared entry point for connector reads and drafts."""
from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path

from services.agent import connectors, outside, search_privacy
from services.brain.paid_call import within

READ_TIMEOUT = 25.0
OUTSIDE_KEPT = outside.KEPT      # the outside reads a card names at most (the first ones of the run)
WORDS = json.loads(Path(__file__).with_name('read_words_en.json').read_text(encoding='utf-8'))
OWN_WORDS = frozenset(WORDS.values())
logger = logging.getLogger(__name__)


class ReadRefused(connectors.ToolFailed):
    site: str | None = None     # the site of a held link that could not be read: the answer's line names it (L1)
    connection_notice: dict | None = None
    code: str | None = None     # the reader's reason, when it gave one (`no_text...`: the page opened without text)
    fixed: bool = False         # its words are Kalmex's own (a connection's code-written sentence), never the source's


class PrivateSearchRefused(ReadRefused):
    code = search_privacy.CODE

    def __init__(self, held):
        super().__init__(self.code)
        self.notice = search_privacy.Notice(search_privacy.notice(held))


async def read(spec, args, links, *, conn, ctx, work=False, fresh=False, pages_left=True, classify=True):
    """The one read of every runtime. A refused or failed read raises ReadRefused; for a page whose link the ledger
    holds it carries that link's site, so the answer can name the source it could not read (never an address the
    ledger does not hold: that may be the model's own words).

    An outside read marks the run when it is attempted, before the source is asked, whatever comes of it (S18 -
    HELD-ACTION-CARD fix 3): a failure can carry the source's own words (a page's Content-Type in the page reader's
    refusal, a provider's error), and a run is marked by what may have reached it, never only by a success. What a
    failed read tells the model is `told(exc)`: Kalmex's own words only."""
    site = None
    if spec.name == 'browse_page':
        from services.agent.trusted_links import address_of
        held = links.opens(args.get('url'))
        site = address_of(held).host if held is not None else None
    marks = classify and spec.kind == 'read' and outside.is_outside(spec.name)
    if marks:
        ctx.outside_read = True         # attempted: fail closed, before the source can answer anything
    try:
        result = await _read(spec, args, links, conn=conn, ctx=ctx, work=work, fresh=fresh, pages_left=pages_left)
    except BaseException as exc:
        if isinstance(exc, PrivateSearchRefused):
            raise  # the site's name may itself be private
        if isinstance(exc, ReadRefused):
            exc.site = site
        if marks:
            seen(ctx, spec, None, site)
        raise
    search_privacy.record(ctx, spec.name, result)
    if marks:
        seen(ctx, spec, result, site)
    return result


def told(exc: BaseException) -> str:
    """THE words a failed read reaches the model in: Kalmex's own, never the text of the failure. A source's failure can
    carry the source's own words, so only a sentence Kalmex wrote passes: one of WORDS, a connection's
    code-written sentence (`fixed`), a not-connected sentence (connectors.NotConnected, raised by Kalmex's own code
    with its own words). The page that opened with no text is said as that."""
    if isinstance(exc, PrivateSearchRefused):
        return exc.notice
    if getattr(exc, 'code', None) == 'no_text_script':
        return WORDS['page_script']
    if str(getattr(exc, 'code', None) or '').startswith('no_text'):
        return WORDS['page_no_text']
    if isinstance(exc, asyncio.TimeoutError):
        return WORDS['timed_out']
    text = str(exc).strip()
    if text and (text in OWN_WORDS or getattr(exc, 'fixed', False) or isinstance(exc, connectors.NotConnected)):
        return text
    return WORDS['failed']


def seen(ctx, spec, result, site: str | None = None) -> None:
    """The one mark of an outside read (S18 - HELD-ACTION-CARD D1; its origin from services/agent/outside.py, the one
    list in data, fail closed): a read whose result can carry text written outside the business marks the run
    (`outside_read`, so every outward action after it is asked on its card) and records what it was, code-built: the
    catalogue's source words and who it came from when the result itself names it (an e-mail's sender address, the
    site of a page the ledger holds). Never the model's words."""
    from services.mail_people import parseaddr
    ctx.outside_read = True
    message = result.get('message') if isinstance(result, dict) and isinstance(result.get('message'), dict) else result
    sender = parseaddr(str(message.get('from') or ''))[1] if isinstance(message, dict) else ''
    entry = {'source': spec.source or spec.label, 'from': (sender if '@' in sender else '') or site or ''}
    kept = getattr(ctx, 'outside_seen', None)
    if isinstance(kept, list) and entry not in kept and len(kept) < OUTSIDE_KEPT:
        kept.append(entry)


async def _read(spec, args, links, *, conn, ctx, work, fresh, pages_left):
    if isinstance(ctx, connectors.ToolContext):
        ctx.require_client()
    live = isinstance(conn, connectors.LiveConnectors)

    async def call():
        if spec.name == 'browse_page':
            from services import page_reader
            if live and not page_reader.switched_on(ctx.workspace_id):
                raise page_reader.unavailable()
            if not pages_left:
                raise ReadRefused(WORDS['page_limit'])
            address = links.opens(args.get('url'))
            if address is None:
                raise ReadRefused(WORDS['link_refused'])
            search_privacy.given_site(ctx, address)
            if not live:
                return await conn.call(spec.name, {**args, 'url': address}, ctx)
            # the reader follows a redirect only within the address's own site (page_reader.same_site); the ledger
            # records where the read ended, as a page of this read
            page = await page_reader.read(ctx, address, str(args.get('look_for') or ''))
            if not isinstance(page, dict):
                return page
            if page.get('final_url'):
                links.add_page_link(page['final_url'], address)
            for link in page.get('links', ()):
                links.add_page_link(link['url'], page.get('final_url') or address, label=link['label'])
            for url in page.get('sitemap', ()):
                links.add_page_link(url, page.get('final_url') or address, label='')
            for shown in page.get('pictures', ()):       # S18.376: a picture the page lists may be read by its address
                links.add_page_link(shown['address'], page.get('final_url') or address, label=shown['alt'])
            return page
        if spec.name == 'web_search':
            if live and not connectors._web_search_on(ctx.workspace_id):
                raise connectors.NotConnected(connectors.SEARCH_OFF)
            if fresh:
                from services import web_search
                return await web_search.search(ctx, fresh=True, **connectors._search_args(args))
        return await conn.call(spec.name, args, ctx)

    try:
        with within(READ_TIMEOUT):
            result = await asyncio.wait_for(call(), READ_TIMEOUT)
    except connectors.ConnectionProblem as exc:
        notice = exc.notice
        if notice and all(n.get('connection_id') != notice.get('connection_id') for n in ctx.connection_notices):
            ctx.connection_notices.append(dict(notice))
        # the connection's own sentence (services/agent/connection_state.py, code-written): what the chat's model words
        refused = ReadRefused(str(exc) or WORDS['failed'])
        refused.connection_notice = notice
        refused.fixed = True
        raise refused from None
    except (ReadRefused, connectors.NotConnected):
        raise
    except asyncio.TimeoutError:
        raise ReadRefused(WORDS['timed_out']) from None
    except connectors.ToolFailed as exc:
        # a connector's or the reader's own failure sentence, as the chat had it before the door (parity); work
        # answers its model with the plain failure, or the page's own reason.
        # The log names the reason by its code-written code (page_reader.PageUnreadable, PageRefused), never text.
        code = getattr(exc, 'code', None)
        logger.warning('read %s failed (%s%s)', spec.name, type(exc).__name__, f': {code}' if code else '')
        refused = ReadRefused(str(exc)[:200] or WORDS['failed'])
        refused.code = code if isinstance(code, str) else None
        raise refused from None
    except Exception as exc:
        logger.warning('read %s failed (%s)', spec.name, type(exc).__name__)
        raise ReadRefused(WORDS['failed']) from None
    return result
