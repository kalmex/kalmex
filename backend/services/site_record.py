"""Static page evidence and bounded discovery. Only structured same-origin rows enter the ledger."""
from __future__ import annotations

import json
import re
from urllib.parse import urljoin
from xml.etree import ElementTree

from services.agent.trusted_links import address_of


HIDDEN = re.compile(r'(?:^|;)\s*(?:display\s*:\s*none|visibility\s*:\s*(?:hidden|collapse)|opacity\s*:\s*0)\s*(?:!important)?(?:;|$)', re.I)


def invisible(node):
    attrs = node.attributes
    return ('hidden' in attrs or (attrs.get('aria-hidden') or '').lower() == 'true'
            or bool(HIDDEN.search(attrs.get('style') or '')))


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
