# Provider logos

The kit part `ProviderMark` (src/js/marks.js, src/react/parts.jsx) shows a service's logo next to its name in
Connections. Each logo is decorative (aria-hidden); the name is always written beside it. Every logo is drawn the same
way: the brand's own monochrome drawing, unchanged and never stretched, in the kit's text colour on the mark's small
tile. A service without a logo here gets a neutral letter tile.

Source of every file in src/logos: the `simple-icons` package, version 16.35.0, through jsDelivr
(cdn.jsdelivr.net/npm/simple-icons@16.35.0/icons/<name>.svg), fetched on 2 Nov 2026.
simple-icons is CC0 1.0; the logos themselves remain trademarks of their owners and are shown only to name
the service next to its name. The package is not a dependency: only these path drawings are copied, into
marks.js (test/marks.test.mjs keeps marks.js equal to the files).

| Mark key | File | Brand | Used for |
| --- | --- | --- | --- |
| google | google.svg | Google | a Google account |
| gmail | gmail.svg | Gmail | its mail |
| googlecalendar | googlecalendar.svg | Google Calendar | its calendar |
