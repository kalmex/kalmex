"""No hard-coded time zone, Israel time or shekels outside the defaults table and the tests.

    python tools/guards/locale_scan.py                       # check: exit 1 on any hit to replace
    python tools/guards/locale_scan.py --self-test           # the detector against planted examples
    python tools/guards/locale_scan.py --list out.json       # every hit, each marked keep or replace
    python tools/guards/locale_scan.py --list out.json --markdown out.md

Every workspace has its own time zone, currency and language (backend/services/workspace_settings.py),
and every date, time and amount goes through one helper on each side (backend/services/locale_format.py,
frontend/src/lib/format.js). The only places that may name a region's time zone or a currency's code or
sign are the defaults table (backend/services/locale_defaults.py) and test files.

Reads every tracked or new text file of the code (backend, frontend, packages, the database migrations,
db, tools, deploy, CI) in any text format: code, SQL, HTML, CSS, Markdown, JSON, YAML, shell. Not docs/
(the documentation and the evidence describe the presets and the old defaults). The database itself
(the function bodies, column defaults, views and checks of a fully migrated schema) is read with the same
patterns by db/tests/test_locale_schema.py.

Patterns:
  zone          Asia/Jerusalem, Asia/Tel_Aviv, the zone alias Israel (quoted, or after "time zone" or
                ZoneInfo), Etc/GMT-2 and Etc/GMT-3
  currency      ILS (the code, also in lower case as Stripe writes a currency), the shekel sign, also
                escaped (a backslash-u 20aa, an HTML entity, the URL spelling)
  israel        "Israel time", "Israel date", "Israel wall clock" and the like, "(Israel)", a fixed
                UTC+2, UTC+3, GMT+2 or GMT+3, IDT, IST
  offset        a fixed two- or three-hour shift used as a time zone: timezone(timedelta(hours=3)) or
                (minutes=180), now + timedelta(hours=3), a +02:00 or +03:00 offset written into a
                timestamp, interval '3 hours', 3 * 3600 * 1000, 180 * 60000 and a fixed 7200000 or
                10800000 milliseconds (a real duration of three hours is fine as timedelta(minutes=180)
                on its own, never as a zone)
  region        a quoted 'Israel', 'Hebrew', 'Jerusalem' or 'Tel Aviv' given as a fallback or default
                (|| 'Israel', or "Hebrew", = 'Jerusalem'), and a quoted 'Jerusalem' or 'Tel Aviv' anywhere
  shekel        the words shekel, NIS and the Hebrew name or abbreviation of the currency
  hebrew_month  the Hebrew month names (they belong to the language table of the defaults table)
Each hit outside the allowed files is "replace"; a hit in an allowed file is "keep" with the reason.
"""
import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SKIP_DIRS = {'.git', 'node_modules', '.venv', 'dist', '__pycache__', '.pytest_cache', 'results'}
SCOPES = ('backend/', 'frontend/', 'packages/', 'supabase/', 'db/', 'tools/', 'deploy/', '.github/', '.railway/')
SUFFIXES = {'.py', '.js', '.jsx', '.mjs', '.cjs', '.ts', '.tsx', '.sql', '.html', '.htm', '.css', '.md', '.txt',
            '.json', '.yml', '.yaml', '.toml', '.cfg', '.ini', '.sh', '.ps1', '.svg', ''}
SKIP_FILES = {'frontend/package-lock.json', 'packages/kalmex-ui/package-lock.json', 'package-lock.json'}
HEBREW_MONTHS = ('ינואר', 'פברואר', 'מרץ', 'אפריל', 'יוני', 'יולי', 'אוגוסט', 'ספטמבר', 'אוקטובר', 'נובמבר',
                 'דצמבר')
PATTERNS = {
    'zone': re.compile(r'Asia/(?:Jerusalem|Tel_Aviv)|Etc/GMT-[23]\b|'
                       r'''(?:time zone|timezone|tz|zone|ZoneInfo)\W{0,4}['"`]Israel['"`]|['"`]Israel['"`]\s*\)''', re.I),
    'currency': re.compile(r'''\bILS\b|₪|(?i:currency['"]?\s*[:=]\s*(['"`])ils\1)|(?i:\\u\{?0*20aa\}?|&#x0*20aa;|%E2%82%AA)|&#8362;'''),
    'israel': re.compile(r'Israel(?:i)?[ -]?(?:time|tz|date|day|days|week|weeks|hour|hours|wall[- ]?clock|clock|'
                         r'digits?|calendar|convention|local|midnight|morning|evening)\b|\(Israel\)|'
                         r'(?:UTC|GMT)\s?\+\s?0?[23](?::00)?\b|\bIDT\b|\bIST\b', re.I),
    'offset': re.compile(r'timezone\(\s*timedelta\(\s*(?:hours\s*=\s*[23]|minutes\s*=\s*(?:120|180))\s*\)|'
                         r'[+-]\s*timedelta\(\s*hours\s*=\s*[23]\s*\)|\bFixedOffset\(\s*(?:120|180)\s*\)|'
                         r'\b(?:7_?200_?000|10_?800_?000)\b|\b(?:120|180)\s*\*\s*60_?000\b|\b[23]\s*\*\s*3_?600_?000\b|'
                         r'\d[T ]\d\d:\d\d(?::\d\d(?:\.\d+)?)?\+0[23](?::?00)?\b|'
                         r"interval\s*'[23]\s*hours?'|\b[23]\s*\*\s*(?:60\s*\*\s*60|3600)\s*\*\s*1000\b", re.I),
    'region': re.compile(r'''(?:\|\||\?\?|\bor\b|\bdefault\b|[:=])\s*(['"`])(?:Israel|Hebrew|Jerusalem|Tel Aviv)\1|'''
                         r'''(['"`])(?:Jerusalem|Tel[ -]Aviv)\2'''),
    'shekel': re.compile('(?i)\\bshekels?\\b|\\bNIS\\b|ש"ח|ש״ח|שקל'),
    'hebrew_month': re.compile('(?<![א-ת])(?:' + '|'.join(HEBREW_MONTHS) + ')(?![א-ת])'),
}
DEFAULTS_TABLE = {'backend/services/locale_defaults.py': 'the defaults table',
                  'frontend/src/shell/workspace/regions.js': "the app shell's country table (build S03): the locale, currency "
                                                             'and zone a sign-up country suggests, and the zones that guess it',
                  'frontend/src/shell/i18n/locales/en.json': 'the city names of every zone in the country table (zone.<zone> keys, feedback item 25)',
                  'frontend/src/shell/i18n/locales/he.json': 'the city names of every zone in the country table (zone.<zone> keys, feedback item 25)',
                  'backend/services/agent/source_transcription.json': 'the shape of a price with any currency sign',
                  'backend/services/brain/data/answer_rules_en.json': 'the words for units an answer rule may name',
                  'backend/services/brain/data/commitments_en.json': 'the words for money of every currency Kalmex reads',
                  'backend/services/agent/evidence/data/currencies.json': 'the table of all currencies',
                  'supabase/migrations/20261217120500_service_currency.sql': 'the list of all currencies a price may have',
                  'supabase/migrations/20261231100000_customer_details.sql': 'the list of all currencies a price may have',
                  'backend/services/agent/source_transcription.py': 'the signs of four currencies in a place on a picture',
                  'backend/services/agent/figures.py': 'an example in a comment',
                  'backend/services/mind/sources.py': 'an example in a comment',
                  'frontend/src/hud/chat2/answerBlocks.js': 'an example in a comment',
                  'backend/services/agent/evidence/data/currency_forms_en.json': 'the names of all currencies',
                  }
SELF = {'tools/guards/locale_scan.py'}
# Migrations are history: a later migration replaced what these ones wrote, and the fully migrated
# schema is checked by db/tests/test_locale_schema.py. Any NEW migration with a hit fails.
SUPERSEDED = {
    'supabase/migrations/20260612140840_campaigns.sql':
        'campaigns.geo and campaigns.language defaults, dropped by 20261025000000_workspace_days_and_currency_in_the_database.sql',
    'supabase/migrations/20260622102839_follower_snapshot.sql':
        'follower_snapshots.captured_on default, replaced by a trigger in 20261025000000',
    'supabase/migrations/20260710172705_missions.sql':
        'missions.goal_metric default, replaced by a trigger in 20261025000000',
    'supabase/migrations/20260708092007_projects_goal.sql':
        'an example in a column comment (projects.goal_metric has no currency default)',
    'supabase/migrations/20260830125719_clients.sql':
        'engagements.currency default, replaced by a trigger in 20261025000000',
    'supabase/migrations/20260908223524_email_automation.sql':
        'email_reply_dispatch, redefined in 20261025000000',
    'supabase/migrations/20260909222612_quality_runtime.sql':
        'enqueue_kalmex_cycle, redefined in 20261025000000',
    'supabase/migrations/20260929100327_chat_memory.sql':
        'kalmex_chat_summaries_search, redefined in 20261025000000, and the one-time grouping of the history of the first business',
    'supabase/migrations/20261005003620_mission_ledger_actions.sql':
        'change_mission_progress, redefined by later migrations and last in 20261025000000',
    'supabase/migrations/20261005004140_kalmex_mission_progress.sql':
        'change_mission_progress, redefined by later migrations and last in 20261025000000',
    'supabase/migrations/20261005004856_kalmex_next_owner_actions.sql':
        'change_mission_progress, redefined in 20261025000000',
}


def allowed(rel: str):
    """(True, reason) for files that may hold these values."""
    if rel in DEFAULTS_TABLE:
        return True, DEFAULTS_TABLE[rel]
    if rel in SUPERSEDED:
        return True, 'superseded migration: ' + SUPERSEDED[rel]
    if rel.startswith('supabase/baseline/'):
        return True, 'written from the migrations, which are scanned'
    name = rel.rsplit('/', 1)[-1]
    if rel.startswith(('backend/tests/', 'frontend/tests/', 'frontend/e2e/', 'db/tests/', 'packages/kalmex-ui/test/', 'tools/journeys/', 'tools/mind/')):
        return True, 'test file'
    if name.endswith(('.test.mjs', '.test.js', '.test.jsx', '_test.py')) or name.startswith('test_'):
        return True, 'test file'
    return False, ''


def files():
    out = subprocess.run(['git', '-C', str(ROOT), 'ls-files', '-co', '--exclude-standard', '-z'],
                         capture_output=True, check=True).stdout.decode('utf-8', 'replace')
    for rel in out.split('\0'):
        if not rel or rel in SELF or rel in SKIP_FILES or not rel.startswith(SCOPES) or set(Path(rel).parts) & SKIP_DIRS:
            continue
        if Path(rel).suffix.lower() not in SUFFIXES:
            continue
        p = ROOT / rel
        if p.is_file():
            yield rel, p


def scan_text(rel: str, text: str) -> list:
    ok, why = allowed(rel)
    hits = []
    for no, line in enumerate(text.split('\n'), 1):
        for kind, rx in PATTERNS.items():
            if rx.search(line):
                hits.append({'file': rel, 'line': no, 'kind': kind, 'text': line.strip()[:200],
                             'verdict': 'keep' if ok else 'replace', 'reason': why if ok else
                             'use the workspace setting through locale_format / format.js (or the database helpers)'})
    return hits


def scan():
    hits = []
    for rel, p in files():
        try:
            text = p.read_text(encoding='utf-8')
        except (UnicodeDecodeError, OSError):
            continue
        hits += scan_text(rel, text)
    return hits


# planted examples: each must be found (the basics and the variants the S08 verification found missed),
# and the clean lines must not be
PLANTED = {
    'basic zone': ('backend/services/x.py', "TZ = ZoneInfo('Asia/Jerusalem')"),
    'basic shekel sign': ('frontend/src/x.jsx', 'const price = `₪${n}`'),
    'basic Israel time': ('backend/services/x.py', '# compute the Israel time of the run'),
    'basic code': ('backend/services/x.py', "CURRENCY = 'ILS'"),
    'zone alias Tel Aviv': ('backend/services/x.py', "ZoneInfo('Asia/Tel_Aviv')"),
    'zone alias Israel': ('backend/services/x.py', "tz = ZoneInfo('Israel')"),
    'zone alias Israel in SQL': ('supabase/migrations/29990101000000_x.sql', "select now() at time zone 'Israel';"),
    'fixed +03:00 timestamp': ('backend/services/x.py', "DUE = '2026-10-05T10:00:00+03:00'"),
    'fixed +02:00 timestamp': ('frontend/src/x.js', "new Date('2026-12-05T10:00:00+02:00')"),
    'fixed shift in SQL': ('supabase/migrations/29990101000000_x.sql', "select now() + interval '3 hours';"),
    'fixed shift in JS': ('frontend/src/x.js', 'const local = Date.now() + 3 * 3600 * 1000'),
    'Hebrew month names': ('backend/services/x.py', "MONTHS = ('ינואר', 'פברואר')"),
    'zone in a migration': ('supabase/migrations/29990101000000_x.sql', "select now() at time zone 'Asia/Jerusalem';"),
    'shekel amount in HTML': ('frontend/public/x.html', '<p>Only 99 ₪ a month</p>'),
    'IST': ('backend/services/x.py', "label = '09:00 IST'"),
    'fallback market': ('frontend/src/x.jsx', "const geo = c.geo || 'Israel'"),
    'fallback language': ('backend/services/x.py', '"language": (c.get("language") or "Hebrew")'),
    'NIS in Markdown': ('backend/capabilities.md', '- the price is 50 NIS'),
    # the second verification's five (VERIFY-2.md, item 3)
    'a fixed zone in minutes': ('backend/services/x.py', 'TZ = timezone(timedelta(minutes=180))'),
    'a lowercase code as Stripe writes it': ('backend/services/x.py', "price = {'currency': 'ils', 'amount': 990}"),
    'the escaped shekel sign': ('frontend/src/x.js', "const sign = '" + chr(92) + "u20aa'"),
    'a city default': ('backend/services/x.py', "city = s.get('city') or 'Jerusalem'"),
    'a fixed millisecond offset': ('frontend/src/x.js', 'const local = new Date(Date.now() + 10800000)'),
    'the shekel sign as an HTML entity': ('frontend/public/x.html', '<p>99 &#8362; a month</p>'),
    'a fixed shift of 180 * 60000': ('frontend/src/x.js', 'const shifted = Date.now() + 180 * 60000'),
}
CLEAN = {
    'another zone': ('backend/services/x.py', "ZoneInfo('America/New_York')"),
    'a real duration': ('backend/services/x.py', 'deadline = now + timedelta(minutes=180)'),
    'an instant in UTC': ('backend/services/x.py', "DUE = '2026-10-05T07:00:00+00:00'"),
    'a word with ILS inside': ('backend/services/x.py', 'UTILS = 1  # tools and utils'),
    'Israel in a sentence': ('backend/services/x.py', '# a business in Israel or anywhere else'),
    'a language list': ('backend/services/x.py', '"options": ["English", "Hebrew"]'),
    'a real three-hour duration': ('backend/services/x.py', 'later = now + timedelta(minutes=180)'),
    'words with ils inside': ('backend/services/x.py', "details = 'utils' + 'nails' + 'fils'"),
    'a city in a sentence': ('backend/services/x.py', '# a bakery in Jerusalem or anywhere else'),
    'a language label': ('frontend/src/x.jsx', "language === 'he' ? 'Hebrew' : 'English'"),
    'a test file': ('backend/tests/test_x.py', "ZoneInfo('Asia/Jerusalem')"),
    'the defaults table': ('backend/services/locale_defaults.py', "'timezone': 'Asia/Jerusalem'"),
}


def self_test() -> int:
    bad = []
    for label, (rel, text) in PLANTED.items():
        if not [h for h in scan_text(rel, text) if h['verdict'] == 'replace']:
            bad.append(f'planted, not found: {label}: {text}')
    for label, (rel, text) in CLEAN.items():
        found = [h for h in scan_text(rel, text) if h['verdict'] == 'replace']
        if found:
            bad.append(f'clean, flagged: {label}: {text} ({found[0]["kind"]})')
    print(f'locale scan self-test: {len(PLANTED)} planted examples found, {len(CLEAN)} clean ones left alone'
          if not bad else 'locale scan self-test FAILED:\n  ' + '\n  '.join(bad))
    return 1 if bad else 0


def summary(hits):
    files_by = {}
    for h in hits:
        files_by.setdefault((h['verdict'], h['kind']), set()).add(h['file'])
    out = {}
    for verdict in ('replace', 'keep'):
        for kind in PATTERNS:
            fs = files_by.get((verdict, kind), set())
            out[f'{verdict}:{kind}'] = {'files': len(fs), 'lines': sum(1 for h in hits if h['verdict'] == verdict and h['kind'] == kind)}
    tz = {h['file'] for h in hits if h['kind'] in ('zone', 'israel', 'offset')}
    money = {h['file'] for h in hits if h['kind'] in ('currency', 'shekel')}
    out['files_with_time_zone_hits'] = len(tz)
    out['files_with_currency_hits'] = len(money)
    out['files_to_replace'] = len({h['file'] for h in hits if h['verdict'] == 'replace'})
    return out


def markdown(hits, title):
    s = summary(hits)
    lines = [f'# {title}', '', 'Generated by `python tools/guards/locale_scan.py --list ... --markdown ...`.', '',
             f'- files with a time zone or Israel-time hit: **{s["files_with_time_zone_hits"]}**',
             f'- files with a currency or shekel hit: **{s["files_with_currency_hits"]}**',
             f'- files to replace: **{s["files_to_replace"]}**', '',
             '| verdict | kind | files | lines |', '|---|---|---|---|']
    for key, v in s.items():
        if ':' in key:
            verdict, kind = key.split(':')
            lines.append(f'| {verdict} | {kind} | {v["files"]} | {v["lines"]} |')
    lines += ['', '| file | line | kind | verdict | text |', '|---|---|---|---|---|']
    for h in sorted(hits, key=lambda h: (h['verdict'] != 'replace', h['file'], h['line'])):
        text = h['text'].replace('|', '\\|').replace('`', "'")
        lines.append(f'| {h["file"]} | {h["line"]} | {h["kind"]} | {h["verdict"]}'
                     f'{" (" + h["reason"] + ")" if h["verdict"] == "keep" else ""} | `{text}` |')
    return '\n'.join(lines) + '\n'


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--list', help='write every hit (keep and replace) as JSON to this file')
    ap.add_argument('--markdown', help='also write the list as a Markdown table to this file')
    ap.add_argument('--title', default='Time zone and currency hard-codes')
    ap.add_argument('--self-test', action='store_true', help='the detector against planted examples')
    a = ap.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding='utf-8', errors='replace')
        except Exception:
            pass
    if a.self_test:
        return self_test()
    hits = scan()
    todo = [h for h in hits if h['verdict'] == 'replace']
    if a.list:
        Path(a.list).write_text(json.dumps({'summary': summary(hits), 'hits': hits}, ensure_ascii=False, indent=1),
                                encoding='utf-8', newline='\n')
    if a.markdown:
        Path(a.markdown).write_text(markdown(hits, a.title), encoding='utf-8', newline='\n')
    s = summary(hits)
    print(f'locale scan: {len(hits)} hits in {len({h["file"] for h in hits})} files; to replace: {len(todo)} lines '
          f'in {s["files_to_replace"]} files (time zone files {s["files_with_time_zone_hits"]}, currency files '
          f'{s["files_with_currency_hits"]}, both counts include kept test files)')
    for h in todo[:80]:
        print(f'  {h["file"]}:{h["line"]} [{h["kind"]}] {h["text"][:120]}')
    return 1 if todo else 0


if __name__ == '__main__':
    sys.exit(main())
