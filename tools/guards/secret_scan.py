"""Secret scan.

    python tools/guards/secret_scan.py            # working tree (tracked + new files, not ignored)
    python tools/guards/secret_scan.py --history  # also every commit of the branch (needs gitleaks)

Three checks:
1. gitleaks (https://github.com/gitleaks/gitleaks), found in this order: the KALMEX_GITLEAKS
   setting (full path to the gitleaks executable), gitleaks on PATH, or tools/gitleaks next to the
   repo folder. --history runs `gitleaks git` over the whole history.
2. A pattern scan for common credential formats (always runs, needs nothing installed).
   Secret-named assignments are checked according to the source file's syntax.
3. No .env file is tracked, and every .env.example holds placeholders only.

A missing gitleaks is never silent: --history (or KALMEX_REQUIRE_GITLEAKS=1, for CI) stops with an
error and exit code 2; a plain run prints a warning and runs the pattern scan only. KALMEX_GITLEAKS
pointing at a file that does not exist is always an error.
Exit code 1 on any finding.
"""
import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import NamedTuple

ROOT = Path(__file__).resolve().parents[2]
SKIP_DIRS = {'.git', 'node_modules', '.venv', 'dist', '__pycache__'}

PATTERNS = {
    'private key block': re.compile(r'-----BEGIN (?:RSA |EC |OPENSSH |DSA |PGP )?PRIVATE KEY-----'),
    'AWS access key': re.compile(r'\b(?:AKIA|ASIA)[0-9A-Z]{16}\b'),
    'GitHub token': re.compile(r'\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{60,})\b'),
    'OpenAI key': re.compile(r'\bsk-(?:proj-|svcacct-|admin-)?[A-Za-z0-9_-]{32,}\b'),
    'Anthropic key': re.compile(r'\bsk-ant-[A-Za-z0-9_-]{32,}\b'),
    'Google API key': re.compile(r'\bAIza[0-9A-Za-z_-]{35}\b'),
    'Slack token': re.compile(r'\bxox[abprs]-[A-Za-z0-9-]{10,}\b'),
    'Stripe key': re.compile(r'\b(?:sk|rk)_(?:live|test)_[0-9A-Za-z]{16,}\b'),
    'Resend key': re.compile(r'\bre_[A-Za-z0-9]{8}_[A-Za-z0-9]{16,}\b'),
    'JSON web token': re.compile(r'\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{20,}\b'),
    'connection string with password': re.compile(r'\b(?:postgres(?:ql)?|mysql|mongodb(?:\+srv)?|redis)://[^\s:/@]+:[^\s@/]{6,}@'),
}

# This lexer consumes comments and strings before looking for another setting
# inside them. Credential formats are still checked against the original text.
SECRET_KEY = r'[\w-]*(?:API[-_]KEY|SECRET|TOKEN|PASSWORD|SERVICE[-_]ROLE[-_]KEY|PRIVATE[-_]KEY)'
SETTING_KEY = rf'(?:{SECRET_KEY}|"{SECRET_KEY}"|\'{SECRET_KEY}\')'
SPACE = r'[^\S\n]*'
VALUE = (r'(?!your|example|placeholder|changeme|xxx|fixture|test|dummy|fake)'
         r'(?:[A-Z0-9+/_-][A-Z0-9+/=_-]{23,}|eyJ[A-Z0-9_-]{10,}\.[A-Z0-9_-]{20,})')
DOUBLE_STRING = r'"(?:\\[\s\S]|[^"\\\n])*"'
SINGLE_STRING = r"'(?:\\[\s\S]|[^'\\\n])*'"
DOUBLE_LITERAL = rf'"(?={VALUE}){DOUBLE_STRING[1:]}'
SINGLE_LITERAL = rf"'(?={VALUE}){SINGLE_STRING[1:]}"
LITERAL = rf'(?:{DOUBLE_LITERAL}|{SINGLE_LITERAL})'
QUOTED = rf'{DOUBLE_STRING}|{SINGLE_STRING}'
LONG_NUMBER = r'[0-9]{24,}\b'
TRIPLE_QUOTED = r"""(?P<triple>'''|\x22\x22\x22)(?:\\[\s\S]|(?!(?P=triple))[\s\S])*(?:(?P=triple)|\Z)"""
HASH_COMMENT = r'#[^\n]*'
BLOCK_COMMENT = r'/\*[\s\S]*?(?:\*/|\Z)'
CODE_KEY = r'(?<![\w-])[\w]*(?:API_KEY|SECRET|TOKEN|PASSWORD|SERVICE_ROLE_KEY|PRIVATE_KEY)'
CODE_ASSIGNMENT = rf'{CODE_KEY}(?:{SPACE}:[^\n=;]+)?{SPACE}={SPACE}'


def assignment_lexer(assignment, *ignored):
    return re.compile('|'.join((f'(?P<assignment>{assignment})', *ignored)), re.I | re.M)


ENV_ASSIGNMENT = assignment_lexer(
    rf'^{SPACE}(?:export[^\S\n]+)?{SECRET_KEY}{SPACE}={SPACE}(?:{LITERAL}|{VALUE})',
    HASH_COMMENT, QUOTED,
)
SHELL_SINGLE = r"'[^']*'"
SHELL_DOUBLE = r'"(?:\\[\s\S]|[^"\\])*"'
SHELL_DOUBLE_ESCAPE = re.compile(r'\\(?:([$"`\\])|\n)')
SHELL_QUOTED_WORD = re.compile(rf'{SHELL_SINGLE}|{SHELL_DOUBLE}')
SHELL_HEREDOC_EXPANSION = re.compile(r'\\[\\$`]|(?P<command>\$\((?!\()|`)')
SHELL_BACKTICKS = re.compile(r'(?:\\[\s\S]|[^`\\])*`')
SHELL_WORD_PART = rf"""{SHELL_SINGLE}|{SHELL_DOUBLE}|\\[\s\S]|[^\s;&|()<>'"\\]"""
SHELL_TOKEN = re.compile(
    rf'(?P<redirect>(?:[0-9]*)(?:<<<|<<-|<<|<>|<&|>>|>\||>&|[<>])|&>>?)'
    rf'|(?P<boundary>\n|&&|\|\||\|&|[;&|()])'
    rf'|[ \t]+|\\\n|{HASH_COMMENT}|(?P<word>(?:{SHELL_WORD_PART})+)|[^\n]'
)
SHELL_ASSIGNMENT_WORD = re.compile(r'[A-Za-z_][A-Za-z0-9_]*(?:\+)?=')
SHELL_SECRET_ASSIGNMENT = re.compile(
    rf'{SECRET_KEY}(?:\+)?=(?:{LITERAL}|{VALUE})', re.I,
)
SHELL_DECLARATIONS = {'declare', 'export', 'local', 'readonly', 'typeset'}
SHELL_COMMAND_INTRODUCERS = {'!', '{', 'if', 'then', 'elif', 'else', 'while', 'until', 'do'}
SHELL_WRAPPER_OPTIONS_WITH_VALUE = {
    'builtin': set(),
    'command': set(),
    'env': {'-u', '--unset', '-C', '--chdir', '-S', '--split-string', '--argv0'},
    'exec': {'-a'},
    'nice': {'-n', '--adjustment'},
    'nohup': set(),
    'sudo': {'-a', '-C', '-D', '-g', '-h', '-p', '-R', '-r', '-T', '-t', '-U', '-u',
             '--auth-type', '--chdir', '--chroot', '--close-from', '--command-timeout',
             '--group', '--host', '--other-user', '--prompt', '--role', '--type', '--user'},
    'time': {'-f', '-o', '--format', '--output'},
}
SHELL_NON_EXECUTING_OPTIONS = {
    'command': {'-v', '-V'},
    'sudo': {'-e', '-K', '-l', '-v', '-V', '--edit', '--list', '--remove-timestamp', '--validate'},
}
SHELL_DESCRIPTOR_PATH = re.compile(r'(?:/dev/fd/|/proc/self/fd/)([0-9]+)$')
SHELL_DESCRIPTOR_ALIASES = {'/dev/stdin': '0', '/dev/stdout': '1', '/dev/stderr': '2'}
SHELL_DUPLICATE_DESCRIPTOR = re.compile(r'[0-9]+-?$')
ENV_SPLIT_OPTIONS = {'-S', '--split-string'}
ENV_SPLIT_VARIABLE = re.compile(r'\$\{[A-Za-z_][A-Za-z0-9_]*\}')
ENV_SPLIT_ESCAPES = {'f': '\f', 'n': '\n', 'r': '\r', 't': '\t', 'v': '\v',
                     **{char: char for char in "\\'\"#$"}}
JSON_ASSIGNMENT = assignment_lexer(rf'"{SECRET_KEY}"\s*:\s*{DOUBLE_LITERAL}', DOUBLE_STRING)
YAML_BLOCK = (rf'^(?P<indent>[ \t]*)(?:(?P<sequence>- )?(?:[\w.-]+|{QUOTED})[ \t]*:|-)[ \t]+[|>][-+1-9]{{0,2}}'
              r'[ \t]*(?:#[^\n]*)?\n(?:[ \t]*\n|(?P=indent)(?(sequence)  )[ \t]+[^\n]*(?:\n|$))*')
YAML_ASSIGNMENT = assignment_lexer(
    rf'(?:^{SPACE}(?:-[^\S\n]+)?|[{{,]{SPACE}){SETTING_KEY}{SPACE}:{SPACE}(?:{LITERAL}|{VALUE})',
    YAML_BLOCK, HASH_COMMENT, QUOTED,
)
TOML_ASSIGNMENT = assignment_lexer(
    rf'(?:^{SPACE}|[{{,]{SPACE}){SETTING_KEY}{SPACE}={SPACE}(?:{LITERAL}|{LONG_NUMBER})',
    TRIPLE_QUOTED, HASH_COMMENT, QUOTED,
)
PY_ASSIGNMENT = assignment_lexer(
    rf'{CODE_ASSIGNMENT}(?:(?:rb|br|r|b|u)?{LITERAL}|{LONG_NUMBER})',
    TRIPLE_QUOTED, HASH_COMMENT, QUOTED,
)
JS_TEMPLATE = r'`(?:\\[\s\S]|[^`\\])*(?:`|\Z)'
JS_LITERAL = rf'(?:{LITERAL}|`{VALUE}`|{LONG_NUMBER})'
JS_ASSIGNMENT = assignment_lexer(
    rf'{CODE_ASSIGNMENT}{JS_LITERAL}|(?:^|[{{,]){SPACE}{SETTING_KEY}{SPACE}:{SPACE}{JS_LITERAL}',
    BLOCK_COMMENT, r'//[^\n]*', JS_TEMPLATE, QUOTED,
)
SQL_KEY = rf'(?:[\w]+\.)*{SECRET_KEY}'
SQL_DOUBLE = r'"(?:""|[^"])*"'
SQL_SINGLE = r"'(?:''|[^'])*'"
SQL_VALUE = rf"'(?={VALUE}){SQL_SINGLE[1:]}"
SQL_DOLLAR = (r'(?P<routine>\b(?:AS|DO)\s+)?(?P<delimiter>\$(?:[A-Z_]\w*)?\$)'
              r'(?P<body>[\s\S]*?)(?P=delimiter)')
SQL_COMMENT_EDGE = re.compile(r'/\*|\*/')
SQL_ASSIGNMENT = assignment_lexer(
    rf'\bSET\s+(?:(?:LOCAL|SESSION)\s+)?(?:{SQL_KEY}|"{SQL_KEY}")'
    rf'\s*(?:=|\bTO\b)\s*(?:{SQL_VALUE}|{VALUE})'
    rf'|\b(?:pg_catalog\.)?set_config\(\s*\'{SQL_KEY}\'\s*,\s*{SQL_VALUE}',
    r'(?P<sql_comment>/\*)', r'--[^\n]*', SQL_DOLLAR, SQL_DOUBLE, SQL_SINGLE,
)
ASSIGNMENT_LEXERS = {
    '.py': PY_ASSIGNMENT, '.pyw': PY_ASSIGNMENT,
    '.js': JS_ASSIGNMENT, '.mjs': JS_ASSIGNMENT, '.cjs': JS_ASSIGNMENT, '.jsx': JS_ASSIGNMENT,
    '.ts': JS_ASSIGNMENT, '.mts': JS_ASSIGNMENT, '.cts': JS_ASSIGNMENT, '.tsx': JS_ASSIGNMENT,
    '.json': JSON_ASSIGNMENT, '.jsonl': JSON_ASSIGNMENT,
    '.yaml': YAML_ASSIGNMENT, '.yml': YAML_ASSIGNMENT,
    '.toml': TOML_ASSIGNMENT, '.sql': SQL_ASSIGNMENT,
}


def shell_word_value(word):
    parts = re.findall(rf'{SHELL_SINGLE}|{SHELL_DOUBLE}|\\[\s\S]|.', word)
    value = []
    for part in parts:
        if part.startswith('"'):
            value.append(SHELL_DOUBLE_ESCAPE.sub(r'\1', part[1:-1]))
        elif part.startswith("'"):
            value.append(part[1:-1])
        else:
            value.append(part.removeprefix('\\'))
    return ''.join(value)


def env_split_string(value):
    """Split GNU env's literal argument syntax. Never resolve variables from the host."""
    words, word = [], []
    quote = None
    position = 0
    while position < len(value):
        char = value[position]
        position += 1
        if char == '\\':
            escaped = value[position:position + 1]
            if quote != "'" or escaped in ('\\', "'"):
                position += 1
                if escaped == 'c' and quote is None:
                    break
                if escaped == '_':
                    if quote:
                        word.append(' ')
                        continue
                    char = ' '
                elif escaped in ENV_SPLIT_ESCAPES:
                    word.append(ENV_SPLIT_ESCAPES[escaped])
                    continue
                else:
                    return None
        if quote is None and char in ' \t\n\r\v\f':
            if word:
                words.append(''.join(word))
                word.clear()
        elif char == '#' and quote is None and not word:
            break
        elif char == quote:
            quote = None
        elif quote is None and char in "'\"":
            quote = char
            word.append('')
        elif char == '$' and quote != "'":
            variable = ENV_SPLIT_VARIABLE.match(value, position - 1)
            if variable is None:
                return None
            position = variable.end()
            # Keep the word position without guessing the variable's contents.
            word.append('\0')
        else:
            word.append(char)
    if quote is not None:
        return None
    if word:
        words.append(''.join(word))
    return words


def shell_wrapper_option(wrapper, word):
    """Return the value-taking flag and attached value, or None for a query."""
    with_value = SHELL_WRAPPER_OPTIONS_WITH_VALUE[wrapper]
    non_executing = SHELL_NON_EXECUTING_OPTIONS.get(wrapper, ())
    if word.startswith('--'):
        flag, assignment, value = word.partition('=')
        if flag in non_executing or flag in ('--help', '--version'):
            return None
        if flag in with_value:
            return flag, value if assignment else None
        return '', None
    for index, letter in enumerate(word[1:], start=1):
        flag = '-' + letter
        if flag in non_executing:
            return None
        if flag in with_value:
            return flag, word[index + 1:] or None
    return '', None


class ShellWord(NamedTuple):
    value: str
    offset: int
    source: str


def shell_command(tokens):
    """Yield assignments and resolve the program, keeping source offsets for its arguments."""
    words = [ShellWord(shell_word_value(token.group()), token.start(), token.group()) for token in tokens]
    index = 0
    while index < len(words) and SHELL_ASSIGNMENT_WORD.match(words[index].source):
        if SHELL_SECRET_ASSIGNMENT.match(words[index].source):
            yield words[index].offset
        index += 1
    persistent = [word.value for word in words[index:]] in (['exec'], ['exec', '--'])
    split = False
    while index < len(words):
        wrapper = words[index].value.rsplit('/', 1)[-1]
        if wrapper not in SHELL_WRAPPER_OPTIONS_WITH_VALUE:
            break
        index += 1
        options = True
        while index < len(words):
            word = words[index].value
            if ((wrapper == 'sudo' and SHELL_ASSIGNMENT_WORD.match(word))
                    or (wrapper == 'env' and '=' in word and (not options or not word.startswith('-')))):
                if SHELL_SECRET_ASSIGNMENT.match(word):
                    yield words[index].offset
                options = False
            elif options and word == '--':
                options = False
            elif options and (word.startswith('-') and (word != '-' or wrapper == 'env')):
                option = shell_wrapper_option(wrapper, word)
                if option is None:
                    return [], False, split
                flag, value = option
                argument = index + int(bool(flag) and value is None)
                if argument >= len(words):
                    return [], False, split
                if wrapper == 'env' and flag in ENV_SPLIT_OPTIONS:
                    operand = words[argument]
                    expanded = env_split_string(operand.value if value is None else value)
                    if expanded is None:
                        return [], False, split
                    words[index:argument + 1] = [
                        ShellWord(part, operand.offset, part) for part in expanded
                    ]
                    split = True
                    continue
                index = argument
            else:
                break
            index += 1
    if index < len(words) and words[index].value in SHELL_DECLARATIONS:
        for word in words[index + 1:]:
            candidate = word.source
            if SHELL_QUOTED_WORD.fullmatch(candidate):
                candidate = candidate[1:-1]
            if SHELL_ASSIGNMENT_WORD.match(candidate) and SHELL_SECRET_ASSIGNMENT.match(candidate):
                yield word.offset
    return words[index:], persistent, split


def shell_descriptor_path(path):
    if match := SHELL_DESCRIPTOR_PATH.fullmatch(path):
        return match[1].lstrip('0') or '0'
    return SHELL_DESCRIPTOR_ALIASES.get(path)


def shell_input(words):
    """Return the input descriptor and, for -c, the index of the script argument."""
    if not words:
        return None, None
    command = words[0]
    if command == 'eval':
        return '0', None
    if command in ('source', '.'):
        operand = next(iter(words[2:] if words[1:2] == ['--'] else words[1:]), '')
        return shell_descriptor_path(operand), None
    if command.rsplit('/', 1)[-1] not in ('bash', 'sh', 'zsh'):
        return None, None
    stdin = False
    options = iter(enumerate(words[1:], start=1))
    for index, option in options:
        if option in ('-o', '+o', '-O', '+O', '--rcfile', '--init-file'):
            next(options, None)
        elif option in ('-', '--'):
            _, operand = next(options, (None, None))
            return ('0' if stdin or operand is None else shell_descriptor_path(operand)), None
        elif option.startswith('--') or option.startswith('+'):
            continue
        elif option.startswith('-'):
            if 'c' in option:
                return None, index + 1 if index + 1 < len(words) else None
            stdin |= 's' in option
        else:
            return ('0' if stdin else shell_descriptor_path(option)), None
    return '0', None


def shell_redirect_descriptors(descriptors, redirects):
    for target, operator, word, heredoc in redirects:
        source = None
        if operator.startswith('&'):
            descriptors.pop('1', None)
            descriptors.pop('2', None)
            continue
        if operator in ('<&', '>&') and SHELL_DUPLICATE_DESCRIPTOR.fullmatch(word):
            source_fd = word.rstrip('-').lstrip('0') or '0'
            source = descriptors.get(source_fd)
            if word.endswith('-'):
                descriptors.pop(source_fd, None)
        elif operator in ('<', '<>'):
            source = descriptors.get(shell_descriptor_path(word))
        if heredoc is not None:
            descriptors[target] = heredoc
        elif source is not None:
            descriptors[target] = source
        else:
            descriptors.pop(target, None)
    return descriptors


def heredoc_expansion_offsets(text):
    position = 0
    while match := SHELL_HEREDOC_EXPANSION.search(text, position):
        position = match.end()
        if match.group('command') == '$(':
            position = yield from shell_assignment_offsets(text, position, in_substitution=True)
        elif match.group('command') == '`' and (closing := SHELL_BACKTICKS.match(text, position)):
            for offset in shell_assignment_offsets(text[position:closing.end() - 1]):
                yield position + offset
            position = closing.end()


def shell_command_offsets(tokens, redirects, inherited, piped, boundary, executed):
    words, persistent, split = yield from shell_command(tokens)
    descriptor, inline = shell_input([word.value for word in words])
    if split and inline is not None:
        script = words[inline]
        if next(shell_assignment_offsets(script.value), None) is not None:
            # Split strings can synthesize newlines, so report the source operand.
            yield script.offset
    descriptors = inherited.copy()
    if piped:
        descriptors.pop('0', None)
    descriptors = shell_redirect_descriptors(descriptors, redirects)
    if persistent and not piped and boundary not in ('|', '|&', '&'):
        inherited.clear()
        inherited.update(descriptors)
    heredoc = descriptors.get(descriptor)
    if heredoc is not None:
        executed.add(heredoc)


def shell_assignment_offsets(text, position=0, *, in_substitution=False):
    """Read shell assignments and return the cursor after a command substitution."""
    redirect = None
    tokens, redirects = [], []
    inherited = {}
    piped = False
    substitutions = []
    heredocs = []
    bodies = []
    executed = set()
    while match := SHELL_TOKEN.match(text, position):
        position = match.end()
        boundary = match.group('boundary')
        if boundary == '(' and (not tokens or text[match.start() - 1:match.start()] == '$'):
            substitutions.append((tokens, redirect, redirects, inherited, piped))
            tokens, redirect, redirects, inherited, piped = [], None, [], inherited.copy(), False
            continue
        if boundary:
            yield from shell_command_offsets(tokens, redirects, inherited, piped, boundary, executed)
            if boundary == ')' and substitutions:
                tokens, redirect, redirects, inherited, piped = substitutions.pop()
                continue
            piped = boundary in ('|', '|&') or (boundary == '\n' and piped and not redirects and not tokens)
            tokens, redirect, redirects = [], None, []
            if boundary == ')' and in_substitution:
                break
            if boundary == '\n' and heredocs:
                for delimiter, strip_tabs, expands, heredoc in heredocs:
                    start = position
                    end_of_body = position
                    while position < len(text):
                        end = text.find('\n', position)
                        end = len(text) if end < 0 else end
                        line = text[position:end]
                        position = end + 1
                        if (line.lstrip('\t') if strip_tabs else line) == delimiter:
                            break
                        end_of_body = position
                    bodies.append((start, end_of_body, expands, heredoc))
                heredocs.clear()
            continue
        if match.group('redirect'):
            operator = match.group()
            kind = operator.lstrip('0123456789')
            number = operator[:-len(kind)]
            target = (number.lstrip('0') or '0') if number else ('0' if kind.startswith('<') else '1')
            redirect = target, kind
            continue
        word = match.group('word')
        if word is None:
            continue
        if redirect:
            target, kind = redirect
            value = shell_word_value(word)
            heredoc = None
            if kind in ('<<', '<<-'):
                expands = not any(char in word for char in "'\"\\")
                heredoc = match.start()
                heredocs.append((value, kind == '<<-', expands, heredoc))
            redirects.append((target, kind, value, heredoc))
            redirect = None
            continue
        if word in SHELL_COMMAND_INTRODUCERS and all(SHELL_ASSIGNMENT_WORD.match(token.group()) for token in tokens):
            continue
        tokens.append(match)
    else:
        yield from shell_command_offsets(tokens, redirects, inherited, piped, None, executed)
    for start, end, expands, heredoc in bodies:
        body = text[start:end]
        if heredoc in executed:
            for offset in shell_assignment_offsets(body):
                yield start + offset
        if expands:
            for offset in heredoc_expansion_offsets(body):
                yield start + offset
    return position


def assignment_offsets(lexer, text):
    position = 0
    while match := lexer.search(text, position):
        position = match.end()
        if match.group('assignment'):
            yield match.start()
        elif lexer is SQL_ASSIGNMENT and match.group('sql_comment'):
            # PostgreSQL permits block comments within block comments.
            depth = 1
            for edge in SQL_COMMENT_EDGE.finditer(text, position):
                depth += 1 if edge.group() == '/*' else -1
                if depth == 0:
                    position = edge.end()
                    break
            else:
                return
        elif lexer is SQL_ASSIGNMENT and match.group('routine'):
            # A dollar-quoted routine body is source code. Other dollar-quoted
            # strings are data, just like single-quoted strings.
            for offset in assignment_offsets(lexer, match.group('body')):
                yield match.start('body') + offset


def assignment_lines(path, text):
    name = path.name.lower()
    if name == '.env' or name.startswith('.env.') or name.endswith(('.env', '.env.example')):
        offsets = assignment_offsets(ENV_ASSIGNMENT, text)
    elif path.suffix.lower() in ('.sh', '.bash'):
        offsets = sorted(set(shell_assignment_offsets(text)))
    else:
        lexer = ASSIGNMENT_LEXERS.get(path.suffix.lower())
        if lexer is None:
            return
        offsets = assignment_offsets(lexer, text)
    previous, line = 0, 1
    for offset in offsets:
        line += text.count('\n', previous, offset)
        previous = offset
        yield line


def source_files():
    """Every file of the source: what git knows of, and in an unpacked archive, which has no git, every file that is there."""
    if (ROOT / '.git').exists():
        out = subprocess.run(['git', '-C', str(ROOT), 'ls-files', '-co', '--exclude-standard', '-z'],
                             capture_output=True, check=True).stdout.decode('utf-8')
        names = [n for n in out.split('\0') if n]
    else:
        names = [p.relative_to(ROOT).as_posix() for p in sorted(ROOT.rglob('*')) if p.is_file()]
    return [n for n in names if not set(Path(n).parts) & SKIP_DIRS]


def allowlist():
    """Known fake values in tests (tools/guards/secret-allowlist.json): {path, check, reason}."""
    import json
    p = Path(__file__).resolve().parent / 'secret-allowlist.json'
    return json.loads(p.read_text(encoding='utf-8'))['allow'] if p.exists() else []


def pattern_scan(files):
    findings = []
    allowed = {(a['path'], a['check']) for a in allowlist()}
    for rel in files:
        p = ROOT / rel
        if not p.is_file() or p.stat().st_size > 5_000_000:
            continue
        try:
            text = p.read_text(encoding='utf-8')
        except (UnicodeDecodeError, OSError):
            continue
        assignments = set(assignment_lines(p, text))
        for no, line in enumerate(text.split('\n'), 1):
            for name, rx in PATTERNS.items():
                if rx.search(line) and (rel, name) not in allowed:
                    findings.append(f'{rel}:{no} {name}')
            if no in assignments and (rel, 'secret assignment') not in allowed:
                findings.append(f'{rel}:{no} secret assignment')
    return findings


def env_checks(files):
    findings = []
    for rel in files:
        name = Path(rel).name
        if name == '.env' or (name.startswith('.env.') and not name.endswith('.example')):
            findings.append(f'{rel}: an environment file is in the repo')
        if name.endswith('.env.example') or name == '.env.example':
            for no, line in enumerate((ROOT / rel).read_text(encoding='utf-8').split('\n'), 1):
                if '=' in line and not line.lstrip().startswith('#'):
                    key, _, value = line.partition('=')
                    value = value.split(' #')[0].strip()
                    if re.search(r'(?i)(KEY|SECRET|TOKEN|PASSWORD)$', key.strip()) and value and not re.match(
                            r'(?i)^(<.*>|your[-_].*|changeme|placeholder|example.*|xxx+)$', value):
                        findings.append(f'{rel}:{no} {key.strip()} has a value, not a placeholder')
    return findings


def gitleaks_bin():
    """(path, problem): the gitleaks executable to use, or None and why it is missing."""
    configured = os.getenv('KALMEX_GITLEAKS')
    if configured:
        if Path(configured).is_file():
            return configured, ''
        return None, f'KALMEX_GITLEAKS is set to {configured}, which does not exist'
    for c in (shutil.which('gitleaks'),
              str(ROOT.parent / 'tools' / 'gitleaks' / ('gitleaks.exe' if os.name == 'nt' else 'gitleaks'))):
        if c and Path(c).is_file():
            return c, ''
    return None, ('gitleaks was not found: set KALMEX_GITLEAKS to the full path of the gitleaks executable, '
                  'or put gitleaks on PATH (https://github.com/gitleaks/gitleaks/releases)')


def _report(text: str) -> str:
    """gitleaks' own report without colour codes and without the commit author lines (owner identity)."""
    text = re.sub(r'\x1b\[[0-9;]*m', '', text)
    return '\n'.join(ln for ln in text.splitlines() if not ln.startswith(('Author:', 'Email:')))


def run_gitleaks(exe, history: bool):
    findings = []
    if history:
        # Only the history of the commit under test (HEAD), never every ref the clone happens to hold:
        # CI fetches all branches, and a planted test secret on another branch must not fail this one.
        r = subprocess.run([exe, 'git', str(ROOT), '--no-banner', '--redact', '--verbose', '--exit-code', '1',
                            '--log-opts=--full-history HEAD'], capture_output=True, text=True)
        if r.returncode not in (0, 1):
            findings.append('gitleaks git failed: ' + (r.stderr or r.stdout)[-400:])
        elif r.returncode == 1:
            findings.append('gitleaks git: leaks found in history\n' + _report(r.stdout + r.stderr)[-2000:])
        return findings, 'gitleaks git (whole branch history)'
    with tempfile.TemporaryDirectory() as tmp:
        for rel in source_files():
            src = ROOT / rel
            if src.is_file():
                dst = Path(tmp) / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(src, dst)
        r = subprocess.run([exe, 'dir', tmp, '--no-banner', '--redact', '--verbose', '--exit-code', '1'],
                           capture_output=True, text=True)
    if r.returncode not in (0, 1):
        findings.append('gitleaks dir failed: ' + (r.stderr or r.stdout)[-400:])
    elif r.returncode == 1:
        findings.append('gitleaks dir: leaks found\n' + _report(r.stdout + r.stderr)[-2000:])
    return findings, 'gitleaks dir (working tree)'


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--history', action='store_true')
    a = ap.parse_args(argv)
    files = source_files()
    if not files:
        print(f'ERROR: secret scan found no file to read in {ROOT}: this is a failure, not a pass.', file=sys.stderr)
        return 2
    exe, problem = gitleaks_bin()
    required = a.history or os.getenv('KALMEX_REQUIRE_GITLEAKS') == '1'
    if not exe and (required or os.getenv('KALMEX_GITLEAKS')):
        why = '--history' if a.history else ('KALMEX_REQUIRE_GITLEAKS=1' if required else 'KALMEX_GITLEAKS')
        print('=' * 78, file=sys.stderr)
        print(f'ERROR: secret scan cannot run: {why} needs gitleaks, and {problem}.', file=sys.stderr)
        print('Nothing was scanned by gitleaks; this is a failure, not a pass.', file=sys.stderr)
        print('=' * 78, file=sys.stderr)
        return 2
    findings = pattern_scan(files) + env_checks(files)
    ran = 'pattern scan only (gitleaks not installed)'
    if exe:
        more, ran = run_gitleaks(exe, a.history)
        findings += more
        ran += f' [{exe}]'
    else:
        print(f'WARNING: {problem}. Running the pattern scan only; --history and CI '
              '(KALMEX_REQUIRE_GITLEAKS=1) fail without gitleaks.', file=sys.stderr)
    print(f'secret scan: {len(files)} files, {ran} + pattern scan + env checks: {len(findings)} findings')
    for f in findings:
        print('  ' + f)
        m = re.match(r'([^\s:]+):(\d+) (.+)', f)
        if m and os.getenv('GITHUB_ACTIONS') == 'true':
            print(f'::error file={m.group(1)},line={m.group(2)},title=secret scan::{m.group(3)}: a credential '
                  f'in the code. Remove it, rotate it if it was ever real, and load it from the environment.')
    return 1 if findings else 0


if __name__ == '__main__':
    sys.exit(main())
