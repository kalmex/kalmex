"""Static page evidence and bounded discovery. Only structured same-origin rows enter the ledger."""
from __future__ import annotations

import asyncio
import json
from hashlib import sha256
import re
from urllib.parse import urljoin
from xml.etree import ElementTree

from services.agent.trusted_links import address_of

RESULT_CHARS = 12000          # one tool result, as the AI is given it
MAP_SECONDS = 3
INDEX_LIMIT = 2
HIDDEN = re.compile(r'(?:^|;)\s*(?:display\s*:\s*none|visibility\s*:\s*(?:hidden|collapse)|opacity\s*:\s*0)\s*(?:!important)?(?:;|$)', re.I)


def invisible(node):
    attrs = node.attributes
    return ('hidden' in attrs or (attrs.get('aria-hidden') or '').lower() == 'true'
            or bool(HIDDEN.search(attrs.get('style') or '')))


def navigation(ctx, url, page, text):
    """The common tail is shown once per site in this run."""
    if page.navigation and text != page.navigation:
        key = (origin(address_of(url)), sha256(page.navigation.encode()).digest())
        if key in ctx.page_menus:
            page.details['repeated_navigation_chars'] = len(page.navigation)
            return text.removesuffix(page.navigation).rstrip()
        ctx.page_menus.add(key)
    return text


def plain_values(item, key=''):
    if isinstance(item, dict):
        for name, value in item.items():
            if name != '@context':
                yield from plain_values(value, name)
    elif isinstance(item, list):
        for value in item:
            yield from plain_values(value, key)
    elif item is not None:
        yield f'{key}: {item}'


def metadata(tree, details):
    for node in tree.css('meta[content]'):
        attrs = node.attributes
        if (attrs.get('name') or attrs.get('property') or '').lower() in ('description', 'og:description'):
            details.setdefault('description_not_visible', []).append(attrs['content'])
    for node in tree.css('script[type="application/ld+json"]'):
        try:
            values = list(plain_values(json.loads(node.text())))
            details.setdefault('structured_not_visible', []).extend(values)
        except (ValueError, RecursionError):
            details['unreadable_json_ld'] = details.get('unreadable_json_ld', 0) + 1


def describe(node, details, hidden):
    tag, attrs = node.tag, node.attributes
    prefix = 'hidden_' if hidden else ''
    if tag in ('h1', 'h2', 'h3', 'h4', 'h5', 'h6'):
        details.setdefault(prefix + 'headings', []).append([int(tag[1]), visible_label(node)])
    if tag == 'img' and attrs.get('alt'):
        details.setdefault(prefix + 'image_alt', []).append(attrs['alt'])
    if tag == 'form':
        details.setdefault(prefix + 'forms', []).append({
            'name': attrs.get('name') or attrs.get('aria-label') or attrs.get('id') or '',
            'fields': [field.attributes.get('name') or field.attributes.get('aria-label')
                       or field.attributes.get('id') or field.tag
                       for field in node.css('input,select,textarea,button')
                       if (field.attributes.get('type') or '').lower() != 'hidden']})


def visible_label(node):
    parts, stack = [], [node]
    while stack:
        child = stack.pop()
        if child.tag == '-text':
            parts.append(child.text())
        elif child.is_element_node and (child == node or not invisible(child)):
            if child.tag not in ('script', 'style', 'svg', 'template', 'noscript'):
                stack.extend(reversed(list(child.iter(include_text=True))))
    return ' '.join(''.join(parts).split())


def link_name(node):
    attrs = node.attributes
    name = visible_label(node) or attrs.get('aria-label') or attrs.get('title')
    if not name:
        image = node.css_first('img[alt]')
        name = image.attributes.get('alt') if image else ''
    return ' '.join((name or '').split())


def origin(address):
    return address.scheme, address.host, address.port


def anchors(page, hrefs, url):
    base = address_of(url)
    seen = set()
    page['links'] = []
    page['coverage']['discovered_only'] = ['links', 'sitemap', 'other_site']
    page['link_groups'] = {'links': 'this site', 'other_site': 'other site', 'sitemap': 'this site'}
    page['links_present'] = len(hrefs)
    for href, label, hidden in hrefs:
        href = href.strip()
        if not href or href.startswith('#'):
            continue
        try:
            absolute = urljoin(url, href)
            target = address_of(absolute) if absolute.lower().startswith(('http://', 'https://')) else None
        except ValueError:
            continue
        if not target or not base:
            continue
        address = target.text()
        if address in seen:
            continue
        seen.add(address)
        group = 'links' if origin(target) == origin(base) else 'other_site'
        row = {'label': label or target.host + target.path, 'url': address}
        if hidden:
            row['hidden'] = True
        page.setdefault(group, []).append(row)


def locations(body, url):
    """No entities, index recursion, relative paths, cross-origin targets or inferred paths."""
    if b'<!DOCTYPE' in body.replace(b'\x00', b'').upper():
        return [], 'unsupported'
    root = ElementTree.fromstring(body)
    kind = root.tag.split('}')[-1]
    if kind not in ('urlset', 'sitemapindex'):
        return [], 'unknown'
    index = kind == 'sitemapindex'
    base = address_of(url)
    kept = {}
    refused = 0
    for node in root.findall('{*}sitemap/{*}loc' if index else '{*}url/{*}loc'):
        raw = (node.text or '').strip()
        target = address_of(raw) if raw.lower().startswith('https://') else None
        if (not target or not base or origin(base) != origin(target)
                or index and not target.path.lower().endswith('.xml')):
            refused += 1
            continue
        kept[target.text()] = None
    return list(kept), {'refused': refused, **({'index': len(kept)} if index else {})}


async def _map(ctx, path, url):
    from services import page_reader as reader

    try:
        got = await reader.fetch(path, ctx=ctx, resolver=reader._resolver(), expect=reader.opened(path),
                                 content_types=('text/xml', 'application/xml', 'text/plain'))
        if got['cut']:
            return [], 'too_large'
        return await asyncio.to_thread(locations, got['body'], url)
    except (TimeoutError, reader.ToolFailed, ElementTree.ParseError, ValueError, LookupError, OSError):
        return [], 'unavailable'


async def discover(ctx, page, url):
    address = address_of(url)
    if not address or address.scheme != 'https':
        return
    sites = ctx.mapped_sites
    if origin(address) in sites:
        return
    sites.add(origin(address))
    path = urljoin(url, '/sitemap.xml')
    page['map_status'] = 'timed_out'
    known = {row['url'] for row in page['links']} | {url, page['url']}
    try:
        async with asyncio.timeout(MAP_SECONDS):
            urls, status = await _map(ctx, path, url)
            page['map_status'] = status
            if isinstance(status, dict) and 'index' in status:
                children = [u for u in urls if u != path][:INDEX_LIMIT]
                status['unread_maps'] = len(urls)
                results = await asyncio.gather(*(_map(ctx, child, url) for child in children))
                urls = []
                for rows, info in results:
                    if isinstance(info, dict) and 'index' not in info:
                        urls.extend(rows)
                        status['unread_maps'] -= 1
                        status['refused'] += info['refused']
            page['sitemap'] = [u for u in dict.fromkeys(urls) if u not in known]
    except TimeoutError:
        return


def size(value):
    return len(json.dumps(value, ensure_ascii=False, default=str))


def fit(page, look_for, walked):
    """Count on encoded JSON. Never truncate an address or rely on a final string slice."""
    from services.page_reader import contact_line, excerpt, MAX_LINK_LABEL, MAX_CHARS

    text = page.pop('content')
    omitted = {}
    if len(page['title']) > 300:
        omitted['title_chars'] = len(page['title']) - 300
        page['title'] = page['title'][:300]
    lists = {key: page.pop(key) for key in list(page) if isinstance(page[key], list)}
    budget = RESULT_CHARS - 800 - size(page)
    # Reserve an excerpt even for dense maps. Give external addresses their own share.
    remaining = max(0, budget - min(size(text), 2900))
    for key in ('other_site', 'links', 'sitemap', 'pictures', 'headings', 'forms', *lists):
        if key not in lists:
            continue
        rows = lists.pop(key)
        cap = {'other_site': 1900, 'links': 5100, 'sitemap': 1400, 'pictures': 1900}.get(key, 620)
        reserve = sum(min(240, size(items[0]) + 2) for items in lists.values() if items)
        room = max(0, min(cap, remaining - reserve))
        kept = []
        for row in rows:
            if isinstance(row, dict) and len(row.get('label', '')) > MAX_LINK_LABEL:
                row = dict(row, label=row['label'][:MAX_LINK_LABEL], label_chars_omitted=len(row['label']) - MAX_LINK_LABEL)
            cost = size(row) + 2
            if cost <= room:
                kept.append(row)
                room -= cost
                remaining -= cost
            if room < 4:
                break
        page[key] = kept
        if len(kept) < len(rows):
            omitted[key] = len(rows) - len(kept)
    if 'links_present' in page:
        page['more_links'] = page['links_present'] - len(page['links']) - len(page.get('other_site', []))
        page['coverage']['not_read'] = {key: len(page[key]) for key in page['coverage']['discovered_only']
                                        if page.get(key)}
    page['omitted'] = omitted
    limit = min(MAX_CHARS, max(0, RESULT_CHARS - 340 - size(page)))
    # Keep the end of the article ahead of trailing navigation on a long page.
    core = text.removesuffix(walked.navigation).rstrip() if walked.navigation else text
    source = core if len(core) >= limit and not look_for else text
    content, cut = excerpt(source, look_for, limit)
    contacts = contact_line(walked, content)
    suffix = '\n\n' + contacts if contacts else ''
    if size(suffix) > limit // 2:
        omitted['contact_chars'] = len(suffix)
        suffix = ''
    while content and size(content + suffix) > limit:
        limit_chars = max(0, len(content) - max(1, (size(content + suffix) - limit + 5) // 6))
        content = excerpt(source, look_for, limit_chars)[0] if limit_chars > 40 else ''
    page['content'] = content + suffix
    if cut or len(content) < len(text):
        omitted['text_chars'] = max(0, len(text) - len(content))
    page['cut'] |= bool(omitted)
