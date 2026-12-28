# Provider logos

The kit part `ProviderMark` (src/js/marks.js, src/react/parts.jsx) shows a company's or service's logo next to
its name in AI keys, Connections and AI models. Each logo is decorative (aria-hidden); the name is always
written beside it. Every logo is drawn the same way: the brand's own monochrome drawing, unchanged and never
stretched, in the kit's text colour on the mark's small tile. A provider without a usable logo, and any
provider the kit does not know, gets a neutral letter tile; the phone line uses the kit's phone icon.

Source of every file in src/logos: the `simple-icons` package, version 16.35.0, through jsDelivr
(cdn.jsdelivr.net/npm/simple-icons@16.35.0/icons/<name>.svg), fetched on 2 Nov 2026.
simple-icons is CC0 1.0; the logos themselves remain trademarks of their owners and are shown only to name
the service next to its name. The package is not a dependency: only these path drawings are copied, into
marks.js (test/marks.test.mjs keeps marks.js equal to the files).

| Mark key | File | Brand | Used for |
| --- | --- | --- | --- |
| anthropic | anthropic.svg | Anthropic | AI keys, AI models |
| googleai | googlegemini.svg | Google Gemini | Google AI in AI keys and AI models |
| google | google.svg | Google | Gmail and Calendar in Connections |
| gmail | gmail.svg | Gmail | available for a mail-only row |
| googlecalendar | googlecalendar.svg | Google Calendar | available for a calendar-only row |
| facebook | facebook.svg | Facebook | Connections |
| instagram | instagram.svg | Instagram | Connections |

Letter tiles: OpenAI ("O") and LinkedIn ("in") are not in simple-icons (both brands asked to be removed), so
they keep the letter tile until an official monochrome logo from their brand pages is approved and added.
Phone and messaging: the kit's `phone` icon (not a company).
