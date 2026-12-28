"""Public reads for the mind tool. Never execute page code or follow page instructions."""
import asyncio
import json
import re
from datetime import datetime, timezone
from urllib.parse import unquote, urljoin, urlsplit
from urllib.robotparser import RobotFileParser
from xml.etree import ElementTree as XML

from selectolax.lexbor import LexborHTMLParser

from services import apart, chat_pdf, page_reader as reader, site_record, web_search
from services.agent.connectors import NotConnected, ToolFailed
from services.agent.source_transcription import RULE
from services.agent.trusted_links import PERSON, TrustedLinks, address_of
from services.mind import openable

XML_TYPES = ('application/xml', 'text/xml', 'application/rss+xml', 'application/atom+xml', 'text/plain')
PAGE_TYPES = (*reader.TYPES, *RULE['image_types'], chat_pdf.MIME)
# Also supply this trusted constant to the loop's system message. A tool result alone
# cannot give a page rule higher authority than the page's own words.
SOURCE_RULE = reader.RULE
FIELDS = re.compile(r'^(name|headline|description|articleBody|body|text|title|summary|'
                    r'openingHours|telephone|streetAddress|addressLocality|price|content)$', re.I)


class StopRead(Exception):
    """No fallbacks across a refusal."""


class JobPage(dict):
    """A job checkpoints the page itself. It need not fit the short chat tool envelope."""


def permitted(policy, url):
    agent = 'KalmexPageReader'
    if not policy.can_fetch(agent, url):
        return False
    # Python 3.12's parser treats '*' and trailing '$' as literals. Conservatively
    # honor those exclusions too, without evaluating a site's regular expression.
    target = unquote(urlsplit(url).path + ('?' + urlsplit(url).query if urlsplit(url).query else ''))
    entries = [entry for entry in policy.entries if entry.applies_to(agent)]
    if not entries and policy.default_entry:
        entries = [policy.default_entry]
    for entry in entries:
        for rule in entry.rulelines:
            pattern = unquote(rule.path)
            if rule.allowance or not pattern:
                continue
            parts = pattern.removesuffix('$').split('*')
            if not target.startswith(parts[0]):
                continue
            rest = target[len(parts[0]):]
            for part in parts[1:-1]:
                if part and part not in rest:
                    break
                if part:
                    rest = rest.partition(part)[2]
            else:
                if len(parts) == 1:
                    if not pattern.endswith('$') or not rest:
                        return False
                elif (rest.endswith(parts[-1]) if pattern.endswith('$') else parts[-1] in rest):
                    return False
    return True


class Reader:
    def __init__(self, ctx):
        self.ctx = ctx
        self.robots = {}
        self.named = None       # the page the person gave: opened for them, not crawled

    async def allowed(self, url):
        path = urljoin(url, '/robots.txt')
        if path not in self.robots:
            policy, missing = RobotFileParser(), ''
            try:
                got = await self.get(path, reader.TYPES, robots=True)
                if got['cut']:
                    missing = 'Incomplete robots.txt'
                else:
                    policy.parse(got['body'].decode('utf-8-sig', 'replace').splitlines())
            except (StopRead, reader.PageStatus) as exc:
                missing = '' if getattr(exc, 'status', 0) in (404, 410) else 'robots.txt unavailable'
                policy.allow_all = True
            except (ToolFailed, ValueError, TimeoutError):
                missing = 'Could not verify robots.txt'
            self.robots[path] = policy, missing
        policy, missing = self.robots[path]
        if missing:
            # rules that can not be read stop Kalmex from going on by itself, never the one page the person gave
            if url != self.named:
                raise StopRead(missing)
        elif not permitted(policy, url):
            raise StopRead('Disallowed by robots.txt')

    async def get(self, url, types=PAGE_TYPES, robots=False):
        try:
            return await reader.fetch(url, ctx=self.ctx, resolver=reader._resolver(),
                                      language=getattr(self.ctx, 'language', 'en'),
                                      expect=reader.opened(url), content_types=types,
                                      before_get=None if robots else self.allowed)
        except reader.PageStatus as exc:
            if exc.status in (401, 403, 407, 429, 451):
                raise StopRead(f'Login required or blocked ({exc.status})') from None
            raise

    async def auxiliary(self, url):
        try:
            async with asyncio.timeout(4):
                got = await self.get(url, XML_TYPES)
                if not got['cut'] and b'<!DOCTYPE' not in got['body'].replace(b'\0', b'').upper():
                    return got['body']
        except (TimeoutError, ToolFailed, ValueError):
            pass
        return b''

    async def sitemap(self, url):
        policy, _ = self.robots.get(urljoin(url, '/robots.txt')) or (RobotFileParser(), '')
        paths = [p for p in policy.site_maps() or [] if reader.same_site(url, p)]
        path = paths[0] if paths else urljoin(url, '/sitemap.xml')
        try:
            rows, info = await _locations(await self.auxiliary(path), url)
            if rows and 'index' in info:
                rows, info = await _locations(await self.auxiliary(rows[0]), url)
            return [] if 'index' in info else rows[:100]
        except (XML.ParseError, ValueError, LookupError, ToolFailed):
            return []


async def _locations(body, url):
    return await apart.run(site_record.locations, body, url, size=body)


def result(road, url, question, text='', title='', links=(), missing='', *, job=False):
    # Bound very large pages too. A job must be able to store several in its 1 MB checkpoint.
    excerpt, cut = reader.excerpt(text.replace('\0', ''), question, limit=48000 if job else 7200)
    if cut:
        missing += ' Showing an excerpt.'
    shown = []
    for link in links:
        if len(json.dumps(shown + [link], ensure_ascii=False)) > 2200:
            break
        shown.append(link)
    return dict(title=title.replace('\0', '')[:300], text=excerpt, links=shown, read_with=road,
                missing=missing.strip(), source=url)


def links_of(page, url):
    groups = {'coverage': {}}
    site_record.anchors(groups, page.hrefs, url)
    links = []
    for item in groups['links'] + groups.get('other_site', []):
        if not item.get('hidden'):
            links.append(dict(name=item['label'][:120], url=item['url']))
    return links


def structured(tree):
    for mime, road in [('application/ld+json', 'JSON-LD'), ('application/json', 'page data')]:
        lines = {}
        for node in tree.css(f'script[type="{mime}"]'):
            try:
                for line in site_record.plain_values(json.loads(node.text())):
                    key, _, value = line.partition(': ')
                    if FIELDS.fullmatch(key) and value.strip():
                        lines[line] = None
            except (ValueError, RecursionError):
                continue
        if lines:
            yield road, '\n'.join(lines)


def feed_text(body):
    try:
        root = XML.fromstring(body)
    except (XML.ParseError, ValueError, LookupError):
        return ''
    lines = []
    for item in root.iter():
        if item.tag.split('}')[-1] in ('entry', 'item'):
            for child in item:
                if child.tag.split('}')[-1] in ('title', 'summary', 'description', 'content'):
                    lines.append(''.join(child.itertext()).strip())
    return '\n'.join(lines).strip()


def enough(text):
    return len(text.strip()) >= 100


async def document(client, got, question):
    url, body, kind = got['final_url'], got['body'], got['type']
    if got['cut']:
        return result('document', url, question, missing='Download exceeded the size limit.')
    if kind == chat_pdf.MIME:
        data = await asyncio.to_thread(chat_pdf.inspect_pdf, body, False)
        missing = {'pdf_scan': 'Scanned PDF lacks a text layer. Supply page pictures for transcription.',
                   'pdf_limit': 'PDF exceeds the reading limit.'}.get(data.get('error'), '')
        if data.get('confirm'):
            missing = 'Upload the PDF to confirm reading more than ten pages.'
        text = '\n'.join(p['text'] for p in data.get('pages', ()))
        return result('PDF', url, question, text, missing=missing or ('' if text else 'Unreadable PDF.'),
                      job=bool(getattr(client.ctx, 'job_id', None)))
    if client.ctx is not None:
        from services.ai.errors import ProviderError
        from services.ai.router import RouterError
        try:
            source = await reader.picture_source(client.ctx, url, url, kind, body)
            return result('picture', url, question, source.text,
                          missing='Some text is unclear.' if RULE['unclear'] in source.text else '')
        except (ToolFailed, NotConnected, ProviderError, RouterError):
            pass
    return result('picture', url, question, missing='Picture transcription unavailable.')


def _parsed(got):
    """All that is taken out of a page's markup, as plain data."""
    url, kind = got['final_url'], got['type']
    title, text, page = reader._read_page(got['body'], kind, got['charset'])
    out = dict(title=title, text=text, visible=text.removesuffix(page.navigation).strip(), links=links_of(page, url),
               html=kind != 'text/plain', closed=False, data=[], feeds=[], images=page.images,
               pictures=reader._picture_links(page, url),
               description=next(iter(page.details.get('description_not_visible', ())), '') or '')
    if out['html']:
        tree = LexborHTMLParser(reader._decode(got['body'], got['charset']))
        out.update(closed=tree.css_first('input[type="password"], #challenge-form') is not None, data=list(structured(tree)),
                   feeds=[n.attributes['href'] for n in tree.css('link[href]')
                          if n.attributes.get('type') in XML_TYPES[2:4] and n.attributes['href']])
    return out


async def inspect(client, got, question, *, follow=True):
    url, kind = got['final_url'], got['type']
    if kind not in reader.TYPES:
        return await document(client, got, question)
    page = await apart.run(_parsed, got, size=got['body'])
    title, text, links, visible = (page[k] for k in ('title', 'text', 'links', 'visible'))
    if page['html'] and (page['closed'] or
                 any(re.match(r'^(access denied|just a moment|verify you are human|sign in to continue)',
                              value, re.I) for value in (title, text))):
        raise StopRead('Login or browser challenge required')
    best = result('page', url, question, text, title, links[:12],
                  'Download incomplete.' if got['cut'] else '', job=bool(getattr(client.ctx, 'job_id', None)))
    if enough(visible):
        return best
    best['read_with'] = 'partial page'
    best['missing'] = 'Little or no visible body text.'
    if not page['html']:
        return best
    for road, data in page['data']:
        candidate = result(road, url, question, data, title, links[:12], best['missing'])
        if enough(data):
            return candidate
        if len(data) > len(best['text']):
            best = candidate
    description = page['description']
    if len(description) > len(best['text']):
        best = result('description', url, question, description, title, links[:12], best['missing'])
        if enough(description):
            return best
    if not follow:
        return best
    for href in page['feeds']:
        if feed := reader.same_site(url, urljoin(url, href)):
            body = await client.auxiliary(feed)
            try:
                data = await apart.run(feed_text, body, size=body)
            except ToolFailed:
                data = ''
            if data:
                return result('feed', feed, question, data, title, missing=best['missing'])
            break
    if page['images'] and not visible and client.ctx is not None:
        for link in page['pictures']:
            if reader.same_site(url, link):
                try:
                    image = await document(client, await client.get(link, RULE['image_types']), question)
                    if image['text']:
                        return image
                except ToolFailed:
                    pass
                break
    candidates = {link['url']: link['name'] for link in links if reader.same_site(url, link['url'])}
    for path in await client.sitemap(url):
        candidates.setdefault(path, '')
    terms = set(re.findall(r'\w+', question.lower()))

    def score(path):
        return len(terms.intersection(re.findall(r'\w+', (path + ' ' + candidates[path]).lower())))

    paths = [p for p in candidates if p != url and not urlsplit(p).query
             and not any(skip in p.lower() for skip in reader._SKIP_LINK)]
    for path in sorted(paths, key=score, reverse=True)[:2]:
        try:
            other = await client.get(path, reader.TYPES)
            if other['final_url'] == url:
                continue
            row = await inspect(client, other, question, follow=False)
            if row['read_with'] != 'partial page' and enough(row['text']):
                row['read_with'] = 'same site / ' + row['read_with']
                row['missing'] = 'Original page had little visible text. ' + row['missing']
                return row
        except (ToolFailed, ValueError):
            continue
    return best


async def read_page(url, question='', *, ctx=None, follow=True):
    """The two-argument public probe needs no account. Provider calls require the signed-in tool context."""
    client = Reader(ctx)
    try:
        url = reader.normalise(url)
        reader.opened(url)
    except (ValueError, reader.PageRefused):
        return result('refused', '', question, missing='Invalid public address.')
    client.named = url
    try:
        async with asyncio.timeout(reader.READ_SECONDS):
            got = await client.get(url)
            row = await inspect(client, got, question, follow=follow)
    except StopRead as exc:
        row = result('stopped', url, question, missing=str(exc))
    except reader.PageRefused as exc:
        return result('refused', url, question, missing=str(exc))
    except (ToolFailed, TimeoutError, ValueError):
        row = result('unavailable', url, question, missing='Could not read the page.')
    if (enough(row['text']) and row['read_with'] != 'partial page'
            or row['read_with'] in ('PDF', 'picture', 'document')):
        return row
    # A job can choose another source. Paying for a snippet here would repeat its discovery search.
    if ctx is not None and not getattr(ctx, 'job_id', None) and question.strip() and follow:
        for site, road in [(url, 'site search'), (None, 'question search')]:
            try:
                snippets = await web_search.page_snippets(ctx, question, site)
            except (NotConnected, ToolFailed):
                break
            if snippets:
                item = snippets[0]
                return result(road, item['url'], question, item['snippet'], item['title'],
                              missing='Search excerpt only. ' + (row['missing'] or 'The original page was not fully readable.'))
    row['missing'] += ' No search evidence available.'
    return row


async def _told(ctx, url: str) -> str | dict | None:
    """An address that only stands in a mail or a text somebody else wrote, on a customer's record or on an answer Kalmex offered. Which of many such addresses is opened can carry
    something out, so the person decides once, on a card that shows it whole and who wrote it: the address after their
    yes, else the card. None: nobody wrote this address."""
    from services.mind import actions, sources, words
    if (address := address_of(url)) is None:
        return None
    url = address.text()
    for row in list(getattr(ctx, 'actions', {}).values()):
        payload = row['payload']
        if payload.get('tool') != 'open_link' or payload['content'].get('address') != url:
            continue
        row = ctx.actions[str(row['id'])] = await asyncio.to_thread(actions.one, ctx.client, ctx.workspace_id, row['id'])
        state = actions.state_of(row)
        if state == 'done':                                 # each time by the card itself: the list of free addresses stays as it is
            return url
        if state == 'rejected':
            return {'error': 'The person said no to this address.', 'try': 'Another way. They can still write the address themselves.'}
    who = sources.told(ctx, url) if getattr(ctx, 'outside', None) or getattr(ctx, 'aside', None) else None
    if who is None:
        return None
    if getattr(ctx, 'job_id', None) and (who.startswith(('http://', 'https://')) or who == words('source.answer')):
        # One of the many addresses a page or a search mentions: a card for it would stop the whole job, and there are other sources.
        # One a mail or a file gives still asks: it can be the very thing the job is about.
        return {'error': 'Only the text of a page names this address, so it is not opened inside a job.',
                'try': 'Another source, or an address a search gave. Say in the result what stayed unread.'}
    content = {'address': url}                              # the card says "From ..." by itself for a site nobody else named
    return await actions.ask(ctx, 'open_link', content, shown=None if who in sources.came_from(ctx, content) else {'who': who})


async def allow(ctx, content, key):
    """The yes on the card of an address (actions.py): from now on it may be read in this chat."""
    return {'address': content['address']}


async def run(args: dict, ctx) -> dict:
    from services.mind import opens, sources
    from services.agent import search_privacy
    from services.agent.tools import BY_NAME
    from services.agent.work_read import seen

    ctx.outside_read = True
    url = str(args.get('url') or '')
    if not reader._context_ok(ctx) or not reader.switched_on(ctx.workspace_id):
        return {'error': 'Page reading unavailable.', 'try': 'Check account and page reading settings.'}
    if getattr(ctx, 'links', None) is None:
        ctx.links = TrustedLinks()
        openable.said(ctx, getattr(ctx, 'question', ''), 'message')
    verified = ctx.links.opens(url)
    named = None if verified else openable.named(ctx, url) or await openable.saved(ctx, url)
    url = verified or named or await _told(ctx, url)
    if isinstance(url, dict):
        return url                                          # its card
    if not url:
        return {'error': 'Missing or unverified address.', 'try': 'Use a supplied or discovered link.'}
    search_privacy.given_site(ctx, url)
    seen(ctx, BY_NAME['browse_page'], None, urlsplit(url).hostname)
    alone = openable.by_card(ctx, url) or bool(named)
    row = await read_page(url, str(args.get('question') or ''), ctx=ctx, follow=not alone)
    if alone and row['source'] != url:                      # it led on: what was allowed is still the address on the card
        row = {**row, 'source': url, 'led_to': row['source']}
    if row['text'] and row['read_with'] not in ('site search', 'question search'):
        source = row['source']
        if reader.same_site(url, source):
            openable.read(ctx, source, page=url)
            for link in row['links']:
                openable.read(ctx, link['url'], page=source, label=link['name'])
        evidence = dict(url=source, title=row['title'], content=row['text'],
                        checked_at=datetime.now(timezone.utc).isoformat())
        search_privacy.record(ctx, 'browse_page', evidence)
        ctx.research_results.append(reader.as_research(evidence))
    if not row['text']:
        row.update(error=row['missing'], **{'try': 'Only public pages are readable. A screenshot or pasted text from the '
                                          'page as the person sees it works even behind a sign-in.'})
    if not row['text'] or row['read_with'] in ('site search', 'question search'):
        # Many a site shows its pages to a signed-in browser alone, or to no program. The person's own browser opens the page they
        # asked for; one that a search or the AI brought in is nobody's wish.
        if (named or ctx.links.source_of(url) == PERSON) and not getattr(ctx, 'job_id', None):
            row['try'] = opens.offered(ctx, url)
    output = {'outside': True, 'source_rule': SOURCE_RULE, **row, **({'by_name': True} if named else {})}
    if getattr(ctx, 'job_id', None):
        complete = row['read_with'] in ('page', 'PDF') and bool(row['text']) and not row['missing']
        return JobPage(output, full_read=complete)
    # a read that was refused gave nothing of the page, only our own words for why: nobody from outside spoke here
    return sources.Own(output) if row['read_with'] == 'stopped' and not row['text'] else output
