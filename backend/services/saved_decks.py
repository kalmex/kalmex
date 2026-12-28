"""Bounded deck documents. The database repeats validation for direct RPC callers."""
import json
import re
from functools import lru_cache
from pathlib import Path

KINDS = ('number', 'chart', 'list', 'table', 'action')
MAX_BYTES = 65536


@lru_cache(maxsize=1)
def table():
    """The one table of card sizes (deck_sizes.json), read once. kinds: per kind, from each height up, the narrowest
    width in grid columns at which the card's actions row (its source line and buttons) and its least content fit. grid:
    where that holds: twelve columns at the saved places from a deck grid `twelve_from` px wide up; below it the cards
    flow into columns at least `column` px wide (one on a phone). The editor offers only these sizes (the deck answers
    carry the table), every save obeys it, and a restore or an undo brings back only a version that obeys it."""
    raw = json.loads(Path(__file__).with_name('deck_sizes.json').read_text(encoding='utf-8'))
    kinds, grid = raw.get('kinds'), raw.get('grid')
    if raw.get('schema') != 1 or not isinstance(kinds, dict) or tuple(kinds) != KINDS or not all(
            steps and all(k.isdigit() and 1 <= int(k) <= 12 and type(v) is int and 1 <= v <= 12 for k, v in steps.items())
            for steps in kinds.values()):
        raise ValueError('deck_sizes')
    if not isinstance(grid, dict) or set(grid) != {'twelve_from', 'column'} or not all(
            type(grid[k]) is int for k in grid) or not 200 <= grid['column'] <= 640             or not grid['column'] <= grid['twelve_from'] <= 3840:
        raise ValueError('deck_sizes')
    return {'kinds': kinds, 'grid': grid}


def sizes():
    """Per kind, from each height up, the narrowest width offered (the table's kinds)."""
    return table()['kinds']


def grid():
    """Where the table holds: the deck grid's width from which it has twelve columns, and its least flow column."""
    return table()['grid']


def narrowest(kind, height):
    """The narrowest width offered for a card of this kind and height, or None when the height is not offered."""
    steps = [(int(h), w) for h, w in sizes()[kind].items() if int(h) <= height]
    return max(steps)[1] if steps else None


def validate(layout):
    def bad(reason):
        raise ValueError('deck_' + reason)
    if not isinstance(layout, dict) or set(layout) != {'schema', 'widgets'}:
        bad('shape')
    if type(layout['schema']) is not int or layout['schema'] != 1 or not isinstance(layout['widgets'], list):
        bad('shape')
    if len(layout['widgets']) > 30 or len(json.dumps(layout, ensure_ascii=False).encode()) > MAX_BYTES:
        bad('limit')
    seen, boxes = set(), []
    for w in layout['widgets']:
        if not isinstance(w, dict) or set(w) != {'id', 'kind', 'metric', 'x', 'y', 'w', 'h', 'tone'}:
            bad('widget')
        if not isinstance(w['id'], str) or not re.fullmatch('[a-z][a-z0-9_]{0,47}', w['id']):
            bad('id')
        if w['id'] in seen:
            bad('duplicate')
        seen.add(w['id'])
        if w['kind'] not in KINDS:
            bad('kind')
        if not isinstance(w['metric'], str) or (w['metric'] != 'sample.' + w['kind'] and not re.fullmatch(r'[a-z][a-z0-9_]*(?:\.[a-z0-9_]+){1,5}', w['metric'])):
            bad('metric')
        if w['tone'] not in ('default', 'gold'):
            bad('tone')
        if any(type(w[k]) is not int for k in ('x', 'y', 'w', 'h')):
            bad('bounds')
        x, y, width, height = (w[k] for k in ('x', 'y', 'w', 'h'))
        if not (0 <= x < 12 and 0 <= y < 120 and 1 <= width <= 12 and 1 <= height <= 12
                and x + width <= 12 and y + height <= 120):
            bad('bounds')
        least = narrowest(w['kind'], height)
        if least is None or width < least:
            bad('size')
        if any(x < a+c and a < x+width and y < b+d and b < y+height for a,b,c,d in boxes):
            bad('overlap')
        boxes.append((x,y,width,height))
    return layout


@lru_cache(maxsize=1)
def start():
    """Read and validate the starter layout once per backend process."""
    return validate(json.loads(Path(__file__).with_name('deck_start.json').read_text(encoding='utf-8')))
