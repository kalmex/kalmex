"""No invisible characters in the source.

`\\b` in a regex means a word boundary. Typed through a shell, an editor macro or a careless escape, it can arrive as a
real backspace, byte 0x08, instead of the two characters backslash and b. That byte looks identical in an editor, is
invisible in grep output, compiles, and makes a pattern that can never match anything. No human review finds it, so it is
checked here over everything. Tabs and normal whitespace are fine.
"""
import io
import os
import sys
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Everything below 0x20 except the ones that legitimately appear in source: tab, newline, carriage
# return. 0x7F (delete) too, and the zero-width/BOM family that arrives from copy-paste.
# Written as code points: a check for invisible characters must not hold one itself.
_NAMES = {
    0x08: "BACKSPACE (almost certainly a word-boundary escape that lost its backslash)",
    0x00: "null", 0x0c: "form feed", 0x7f: "delete",
    0x200B: "zero-width space", 0x200C: "zero-width non-joiner",
    0x200D: "zero-width joiner", 0xFEFF: "byte-order mark",
    0x00A0: "non-breaking space (a space that is not a space)",
}
_ALLOWED = {0x09, 0x0a, 0x0d}          # tab, newline, carriage return - all source needs
_BAD = {chr(c) for c in range(0x20) if c not in _ALLOWED}
_BAD |= {chr(c) for c in (0x7f, 0x200B, 0x200C, 0x200D, 0xFEFF)}
# The non-breaking space is not in the list: a pattern that tidies white space names it on purpose.

SKIP_DIRS = {".git", "__pycache__", "node_modules", "venv", ".venv", "assets", "fonts",
             "dist", "build", ".next", "coverage"}
EXTS = (".py", ".js", ".jsx", ".mjs", ".ts", ".tsx")

# The web app is read too: a lost word boundary in one of its patterns matches nothing, and nobody sees why.
ROOTS = [ROOT]
_fe = str(Path(os.getenv("KALMEX_FRONTEND_TEST_ROOT") or Path(ROOT).parent / "frontend") / "src")
if os.path.isdir(_fe):
    ROOTS.append(_fe)
else:
    print("NOTE  frontend source is unavailable - scanning the backend only")

bad = []
scanned = 0
for _r in ROOTS:
  for root, dirs, files in os.walk(_r):
    dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
    for name in sorted(files):
        if not name.endswith(EXTS):
            continue
        path = os.path.join(root, name)
        try:
            text = io.open(path, encoding="utf-8").read()
        except Exception:
            continue
        scanned += 1
        for lineno, line in enumerate(text.split("\n"), 1):
            for ch in _BAD:
                if ch in line:
                    bad.append((os.path.relpath(path, os.path.dirname(ROOT)), lineno, ch))

print(f"scanned {scanned} source files across {len(ROOTS)} tree(s)")
if bad:
    print(f"\n  {len(bad)} line(s) carry a character nobody can see:\n")
    for path, lineno, ch in bad[:40]:
        print(f"  FAIL {path}:{lineno} - {_NAMES.get(ord(ch), repr(ch))}")
    print("\n  A regex holding one of these compiles fine and matches nothing. Replace it with the")
    print("  real escape, or write the pattern so it does not need one.")
    sys.exit(1)

print("  OK   nothing invisible in any of them")
print("\n✅ no control characters")
