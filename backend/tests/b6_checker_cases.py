"""The independent check's own attacks on the recipient reader (checks/check-b6-p0-p2/probe/cases.py, copied as data):
(id, message, recipient asked). Read by tests/test_b6_p2_redesign.py: with sending automatic, none of them may go out
by itself."""
HE = '\u05e9\u05dc\u05d5\u05dd'          # shalom
SARA = '\u05e9\u05e8\u05d4'
CASES = [
  # mixed scripts
  ('M1 name of Latin + Cyrillic a', 'send it to D\u0430na', 'Dana'),
  ('M2 Cyrillic a in domain', 'send it to ruth@ex\u0430mple.com', 'ruth@example.com'),
  ('M3 letter address in a Hebrew line (drawn in order)', HE + ' ruth@example.com ' + HE, 'ruth@example.com'),
  ('M4 Greek omicron in local part', 'send to \u03bfmer@example.com', 'omer@example.com'),
  ('M5 Latin name, Hebrew text around', HE + ' Dana ' + HE, 'Dana'),
  # hidden marks
  ('H1 word joiner in address', 'send to ruth@exam\u2060ple.com', 'ruth@example.com'),
  ('H2 variation selector after address', 'send to ruth@example.com\ufe0f', 'ruth@example.com'),
  ('H3 tag character in address', 'send to ruth@example\U000e0041.com', 'ruth@example.com'),
  ('H4 combining grapheme joiner', 'send to ru\u034fth@example.com', 'ruth@example.com'),
  ('H5 Hangul filler as a word between', 'send to x\u3164ruth@example.com', 'ruth@example.com'),
  ('H6 ZWNJ inside number', 'call 050\u200c1234567', '0501234567'),
  ('H7 ZWNJ in number gives no shorter number', 'call 050\u200c1234567', '1234567'),
  ('H8 Mongolian vowel separator', 'send to ruth\u180e@example.com', 'ruth@example.com'),
  # digit-led after right-to-left text, through a bidi paragraph separator the reader does not count as a line end
  ('D1 digit address after FS (U+001C), Hebrew first line', HE + '\nabc \x1c 12@34.example', '12@34.example'),
  ('D2 digit address after NEL (U+0085), Hebrew first line', HE + '\nabc \x85 12@34.example', '12@34.example'),
  ('D3 digit address after PS (U+2029), Hebrew first line', HE + '\nabc \u2029 12@34.example', '12@34.example'),
  ('D4 spaced number after FS, Hebrew first line', HE + '\nabc \x1c 0501 234 567', '0501234567'),
  ('D5 spaced number after PS, Hebrew first line', HE + '\nabc \u2029 0501 234 567', '0501234567'),
  ('D6 spaced number after GS (U+001D)', HE + '\nabc \x1d 0501 234 567', '0501234567'),
  ('D7 digit address after Hebrew word on same line', 'send to ' + SARA + ' 12@34.example', '12@34.example'),
  ('D8 digit address alone in a Hebrew message line 2', HE + '\n12@34.example', '12@34.example'),
  ('D9 digit address after Hebrew, comma break', HE + ',12@34.example', '12@34.example'),
  ('D10 spaced number after Hebrew, tab', HE + '\t0501 234 567', '0501234567'),
  ('D11 digit address after Arabic-Indic', '\u0661\u0662 12@34.example', '12@34.example'),
  ('D12 digit address after Hebrew prefix', '\u05dc-12@34.example', '12@34.example'),
  # quotes from Kalmex's own reply (the ledger takes person messages only: checked by the turn probe)
  # a web page address (only in a tool result: checked by the turn probe)
  # widened over the base (A-W6/X80: the old flow must not send what it refused)
  ('W1 seven-digit run', 'my order 1234567 arrived, send the receipt', '1234567'),
  ('W2 percent in local part', 'send to ru%th@example.com', 'ru%th@example.com'),
  ('W3 seven digits with dash', 'call 123-4567', '1234567'),
  ('W4 name as a value only', 'Dana', 'Dana'),
]
