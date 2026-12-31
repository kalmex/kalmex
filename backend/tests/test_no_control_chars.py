"""NO INVISIBLE CHARACTERS IN THE SOURCE - the guard for a bug that has now happened three times.

`\\b` in a regex means a word boundary. Typed through a shell, an editor macro or a careless escape,
it can arrive as a REAL BACKSPACE - byte 0x08 - instead of the two characters backslash and b.

That single byte:
  · looks identical in an editor
  · is invisible in grep output
  · compiles without a murmur
  · and produces a pattern that CAN NEVER MATCH ANYTHING

Three times in this project. The morning-brief trigger twice (2026-07 and again in the same session),
and the "who is waiting" ground on 2026-08-05, where it silently disabled the thing that was supposed
to stop Kalmex asking the owner who he meant. Each time it cost an hour of looking at correct-looking code.

So it is checked, once, over everything - because the whole difficulty is that no human review finds
it. Tabs and normal whitespace are fine; this is only about characters that cannot be seen.
"""
import io
import os
import sys
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Everything below 0x20 except the ones that legitimately appear in source: tab, newline, carriage
# return. 0x7F (delete) too, and the zero-width/BOM family that arrives from copy-paste.
# BUILT FROM CODE POINTS, NEVER TYPED. The first version of this file spelled these out as
# literals and promptly failed on itself - a checker for invisible characters cannot contain any.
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
# ⚠ NON-BREAKING SPACE IS NOT IN THAT LIST, deliberately. gmail_inbox normalises whitespace with
# re.sub(r"[ \t\xa0]+", " ", t) and needs the real character inside the class - it is a correct,
# working use. Flagging it would make this guard cry wolf on every run, and a check people learn to
# scroll past is worse than no check. The one that has actually cost hours is the backspace.

SKIP_DIRS = {".git", "__pycache__", "node_modules", "venv", ".venv", "assets", "fonts",
             "dist", "build", ".next", "coverage"}
EXTS = (".py", ".js", ".jsx", ".mjs", ".ts", ".tsx")

# ⚠ THE FRONTEND WAS NEVER SCANNED, and that is where the worst one lived. This checked .py only,
# so three backspaces sat in the chat's file for six days inside the pattern that closes a workspace by
# voice - "close the camera" matched NOTHING in English the entire time, while Hebrew (which needs
# no word boundary) worked, which is what made it look like a language bug. It was reported twice.
# A guard with a blind spot is worse than no guard: it makes everyone believe the file was checked.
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
