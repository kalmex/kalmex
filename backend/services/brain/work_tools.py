"""The abilities of the catalogue: what acts outside, and what only reads."""
from __future__ import annotations

from services.agent.tools import CATALOG

OUTWARD_ABILITIES = tuple(dict.fromkeys(spec.ability for spec in CATALOG if spec.outward and not spec.internal))
# what a chat draft may need read first: the abilities of the catalogue's read tools, so a new
# read tool is a value of the draft act's `reads` with no list written by hand
READ_ABILITIES = tuple(dict.fromkeys(spec.ability for spec in CATALOG if spec.kind == 'read' and not spec.internal))
