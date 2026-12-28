"""Calling codes for the business region choices and the shared storage format."""
import json
import re
from pathlib import Path

DIALING_CODES = json.loads(Path(__file__).with_name('dialing_codes.json').read_text(encoding='utf-8'))
EXTENSION = re.compile(r'\s*(?:extension|ext\.?|x|#)\s*([0-9]+)$', re.I)
KEYPAD = str.maketrans('ABCDEFGHIJKLMNOPQRSTUVWXYZ', '22233344455566677778889999')


class PhoneError(ValueError):
    pass


def international(value: str, country: str | None, limit: int) -> str:
    value = value.strip()
    if not value:
        return ''
    ext = EXTENSION.search(value)
    main = value[:ext.start()] if ext else value
    # Keep dialable vanity numbers such as 1-800-FLOWERS.
    if re.fullmatch(r'\+?[0-9(). -]{4,}-[A-Za-z]{3,}', main):
        main = main.upper().translate(KEYPAD)
    digits = re.sub(r'[^0-9]', '', main)
    if len(digits) < 3 or not re.fullmatch(r'\+?[0-9(). -]+', main):
        raise PhoneError('digits')
    if main.startswith('+'):
        number = '+' + digits
        if not any(number.startswith(code) and len(number) >= len(code) + 3 for code in DIALING_CODES.values()):
            raise PhoneError('form')
    else:
        if country not in DIALING_CODES:
            raise PhoneError('country')
        number = DIALING_CODES[country] + digits.removeprefix('0')
    if ext:
        number += ' ext ' + ext[1]
    if len(number) > limit:
        raise PhoneError('long')
    return number
