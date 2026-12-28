"""Which SQL writes which table: a lexer-level reading of migration files.

Text search missed equivalent spellings (a quoted identifier, other spacing, a write inside dynamic SQL). This reads
SQL as PostgreSQL's lexer does: comments dropped, quoted identifiers unquoted and folded, string constants and
dollar-quoted bodies read again as SQL (a function body, an EXECUTE string), then finds every data-changing statement
(INSERT INTO, UPDATE, DELETE FROM, MERGE INTO, TRUNCATE, COPY ... FROM) and the table it names, inside the function
whose body it is.

    writers(sql) -> [(function or '<top level>', verb, table)]     table as 'schema.name' or 'name'
"""
from __future__ import annotations

import re

_WORD = re.compile(r'[A-Za-z_][A-Za-z0-9_$]*')
_NUMBER = re.compile(r'\d+(\.\d*)?([eE][+-]?\d+)?')
_DOLLAR = re.compile(r'\$([A-Za-z_][A-Za-z0-9_]*)?\$')


def tokens(sql: str) -> list[tuple[str, str]]:
    """[(kind, value)]: kind is 'word' (folded to lower case; a quoted identifier keeps its case), 'string' (the
    constant's text), 'body' (a dollar-quoted text), or 'punct'."""
    out, i, n = [], 0, len(sql)
    while i < n:
        c = sql[i]
        if c.isspace():
            i += 1
        elif sql.startswith('--', i):
            j = sql.find('\n', i)
            i = n if j < 0 else j + 1
        elif sql.startswith('/*', i):
            depth, i = 1, i + 2
            while i < n and depth:
                if sql.startswith('/*', i):
                    depth, i = depth + 1, i + 2
                elif sql.startswith('*/', i):
                    depth, i = depth - 1, i + 2
                else:
                    i += 1
        elif c == '"':
            j, text = i + 1, []
            while j < n:
                if sql[j] == '"' and sql.startswith('""', j):
                    text.append('"'); j += 2
                elif sql[j] == '"':
                    break
                else:
                    text.append(sql[j]); j += 1
            out.append(('word', ''.join(text)))
            i = j + 1
        elif c in "'" or (c in 'eE' and sql.startswith("'", i + 1)):
            escapes = c in 'eE'
            j, text = i + (2 if escapes else 1), []
            while j < n:
                if sql[j] == "'" and sql.startswith("''", j):
                    text.append("'"); j += 2
                elif sql[j] == "'":
                    break
                elif escapes and sql[j] == '\\' and j + 1 < n:
                    text.append(sql[j + 1]); j += 2
                else:
                    text.append(sql[j]); j += 1
            out.append(('string', ''.join(text)))
            i = j + 1
        elif c == '$' and _DOLLAR.match(sql, i):
            tag = _DOLLAR.match(sql, i).group(0)
            j = sql.find(tag, i + len(tag))
            j = n if j < 0 else j
            out.append(('body', sql[i + len(tag):j]))
            i = j + len(tag)
        elif _WORD.match(sql, i):
            m = _WORD.match(sql, i)
            out.append(('word', m.group(0).lower()))
            i = m.end()
        elif _NUMBER.match(sql, i):
            i = _NUMBER.match(sql, i).end()
        else:
            out.append(('punct', c))
            i += 1
    return out


def _name(toks, k):
    """A possibly qualified name starting at k: ('schema.name' or 'name', next index)."""
    if k >= len(toks) or toks[k][0] != 'word':
        return None, k
    parts, k = [toks[k][1]], k + 1
    while k + 1 < len(toks) and toks[k] == ('punct', '.') and toks[k + 1][0] == 'word':
        parts.append(toks[k + 1][1]); k += 2
    return '.'.join(parts), k


def _skip(toks, k, *words):
    while k < len(toks) and toks[k][0] == 'word' and toks[k][1] in words:
        k += 1
    return k


def writers(sql: str, function: str = '<top level>') -> list[tuple[str, str, str]]:
    toks = tokens(sql)
    found = []
    current = function
    for k, (kind, value) in enumerate(toks):
        if kind == 'word' and value in ('function', 'procedure') and k and toks[k - 1][0] == 'word' and toks[k - 1][1] in (
                'create', 'replace'):
            name, _ = _name(toks, k + 1)
            current = name or current
        elif (kind, value) == ('punct', ';'):
            current = function          # the statement ended: what follows belongs to the file (or the outer body)
        elif kind in ('body', 'string'):
            found += writers(value, current if kind == 'body' else current)
        elif kind == 'word':
            verb = table = None
            nxt = toks[k + 1] if k + 1 < len(toks) else ('', '')
            if value == 'insert' and nxt == ('word', 'into'):
                verb, (table, _) = 'insert', _name(toks, k + 2)
            elif value == 'update' and not (k and toks[k - 1] in (('word', 'do'), ('word', 'for'), ('word', 'on'),
                                                                   ('word', 'key'), ('word', 'of'))):
                verb, (table, _) = 'update', _name(toks, _skip(toks, k + 1, 'only'))
            elif value == 'delete' and nxt == ('word', 'from'):
                verb, (table, _) = 'delete', _name(toks, _skip(toks, k + 2, 'only'))
            elif value == 'merge' and nxt == ('word', 'into'):
                verb, (table, _) = 'merge', _name(toks, k + 2)
            elif value == 'truncate':
                verb, (table, _) = 'truncate', _name(toks, _skip(toks, k + 1, 'table', 'only'))
            elif value == 'copy':
                verb, (table, _) = 'copy', _name(toks, k + 1)
            if verb and table:
                found.append((current, verb, table))
    return found


def writes_to(sql: str, table: str) -> list[tuple[str, str]]:
    """[(function, verb)] of every write to `table` ('name' matches with or without a schema)."""
    short = table.split('.')[-1]
    return [(f, v) for f, v, t in writers(sql) if t == table or t == short or t.endswith('.' + short)]
