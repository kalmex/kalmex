# Kalmex interface kit (`@kalmex/ui`)

The one set of parts every Kalmex screen is built from: the stage background, the glass window, buttons,
chips, fields, number and label styles, the snap-grid window manager, toast and captions. Every color,
the glass, the edge light, the shapes, the floating corners and the motion live **only** here.

Source of the look: the approved reference page (design/kalmex-design.src.html, approved 22 Oct 2026
with changes). Status, test results and open decisions: docs/kit/status.md.

## The one rule for screens

Screens choose parts and variants. Screens never write colors, glass, shadows, gradients, rounded or cut
shapes, or inline styles. The guard enforces it:

```
node packages/kalmex-ui/scripts/check-screens.mjs <screen folders>   # exit 1 on any violation
```

Other rules from the reference: one gold (main) action per screen (the kit warns in the console if there
are more), each window glows in one color only (cyan, or gold for value), a number, a state and a button
first with text behind More, and every window opens its own center.

## Change the look: one file

`src/tokens.css` holds every setting. Change a value there and every screen changes; nothing else needs
editing (proved by `test/browser/one-change.test.mjs`). The most used dials:

| What | Setting |
| --- | --- |
| The cyan light (deep, bright, ice, core and the light behind windows follow it) | `--k-cyan` |
| The gold light | `--k-gold`, `--k-gold-bright`, `--k-gold-deep`, `--k-gold-core`, `--k-gold-back` |
| Glass frost | `--k-glass-blur`, `--k-glass-tint`, `--k-glass-grain` |
| Edge-light strength (one dial) | `--k-light` |
| Glow at rest and on hover | `--k-edge-opacity`, `--k-edge-opacity-hover`, `--k-back-opacity`, ... |
| Calm small buttons | `--k-btn-edge-opacity`, `--k-btn-spots`, ... |
| Window cut corners | `--k-cut-window`, `--k-cut-panel`, `--k-cut-round` |
| Button rounding | `--k-radius-button` |
| Floating corners (large windows only) | `--k-corners-min-w`, `--k-corners-min-h`, `--k-main-corners`, `--k-piece-scale`, `--k-piece-bob` |
| Text colors | `--k-text`, `--k-body`, `--k-muted`, `--k-faint`, `--k-placeholder` (all meet WCAG AA) |
| Moving lights and click spin | `--k-lights-move`, `--k-light-speed`, `--k-spin-*` |
| Wave background | `--k-bg-opacity`, `--k-bg-fps`, `--k-bg-cyan-lines`, `--k-bg-gold-lines` |
| Window grid | `--k-deck-cols`, `--k-deck-row`, `--k-deck-gap`, `--k-deck-stack-below` |

The calm high-contrast mode and reduced motion are blocks at the end of the same file.

## Use it in a plain page

```html
<link rel="stylesheet" href="src/tokens.css">
<link rel="stylesheet" href="src/kit.css">
<body class="k-stage">
  <canvas class="k-waves" id="waves" aria-hidden="true"></canvas>
  <main class="k-page">...kit parts...</main>
  <script src="dist/kalmex-ui.js"></script>
  <script>
    const kit = KalmexUI.mountKit({ person: "user-id", background: document.getElementById("waves") });
  </script>
</body>
```

`mountKit` applies the person's settings, frames every `.k` part (now and later), runs the moving lights
and the waves. Build parts with `buildWindow`, `buildButton`, `buildIconButton`, `buildChip`,
`buildField`, `buildPanel`; place windows with `createDeck(container, { layout, screen, person, onOpen })`;
notices with `createToast()` and `createCaptions()`. In an app with a bundler, import the same functions
from `@kalmex/ui` (the ES modules in `src/js`). `dist/kalmex-ui.js` is generated: `node scripts/bundle.mjs`.

## Use it in React

```jsx
import "@kalmex/ui/tokens.css";
import "@kalmex/ui/kit.css";
import { KalmexProvider, StageBackground, Page, Section, Deck, Window, Num, Button, Chip } from "@kalmex/ui/react";

<KalmexProvider person={user.id}>
  <StageBackground voiceActive={speaking} />
  <Page>
    <Section label="Today" title="Good morning">
      <Deck screen="home" person={user.id} layout={[{ id: "money", x: 0, y: 0, w: 5, h: 2 }]} onOpen={(id) => navigate(`/${id}`)}>
        <Window key="money" id="money" title="Money" center="Money center" more="Up 12% on last month.">
          <Num value="48,200" unit="cash" />
        </Window>
      </Deck>
      <Button variant="main" onClick={approve}>Approve and send</Button>
    </Section>
  </Page>
</KalmexProvider>
```

`useKalmex()` gives `{ t, prefs, setPrefs, toast, say, refresh }`. Parts take no `className` or `style`
on purpose. Deck children need stable `id` and `key`; give the `Deck` a new `key` if the set of windows
changes. `StageBackground` takes the same behavior inputs as the main-screen HUD waves (`voiceActive`,
`gold`, `accents`, `violet`, `visualState`, `design`, `waveStage`, `orb`).

## Parts

| Part | Plain markup / builder | React |
| --- | --- | --- |
| Stage and waves | `body.k-stage`, `canvas.k-waves`, `createWaves` | `StageBackground` |
| Glass window (cut corners, floating corners, title bar with Back, More, Open and Close, `tools` for controls of the whole window, scrolls inside) | `buildWindow` | `Window` |
| Compact menu: one row per place, a small icon and the name; rows that open (a form, a group) | `buildMenu` | `Menu`, `MenuItem`, `MenuFold` |
| Table with fixed columns that line up across rows and sections; a row may open something. A table of figures (`figures`, an answer's table): no value is ever cut, each column at least its longest word, a wider table scrolls sideways in its own focusable region, snaps to a column's start, and fades the edge it goes on beyond (`data-k-more`), so a figure cut at that edge never reads as a whole one | `.k-table`, `.k-table__head`, `.k-table__row`; `.k-sidescroll--snap > .k-table--figures` | `Table`, `TableRow` |
| Sideways scroller: a line of parts wider than its room scrolls sideways; the edge it goes on beyond fades (`data-k-more`, `--k-more-fade`), so whatever is cut there reads as going on (a table of figures, the chat's attached files) | `.k-sidescroll`, `.k-sidescroll--snap` | `SideScroll` |
| Section head: title, its state once, a note, one action | `.k-sechead` | `SectionHead` |
| Form row: a fixed label column, one control column (the control, then its action), a note under it | `.k-formrow` | `FormRow` |
| Choice: one dropdown control (the value and an arrow) opening a searchable list in a popover (label required) | `.k-choice` | `Choice` |
| Popover: a panel placed next to the control that opened it, always inside the screen | `.k.k-panel.k-pop` | `Popover`, `placePopover` |
| Dialog: a compact question or a wide reading window | `.k-dialog > .k-win` | `Dialog` |
| A small window about one thing: its name as the title, renamed in place (`titleData`, `rename` of a `Dialog` or `Window`); a value said in one line that opens its exact fields; a row of days; a row of hours (hatched: something stands there already); an on/off switch whose whole row is the press; the foot | `small-window.css` | `Dialog`, `ValueLine`, `DayRow`, `HourRow`, `SwitchRow`, `WindowFoot`, `QuietButton` |
| Exchange: one glass window per question and answer: the question is its title (two lines, the whole on tap), a gold speaker row above a divider, a static core and speaker label beside Copy and Share, white answer text and shared cyan or outlined actions, and a cost foot. Each kind of answer is an `ExchangePart` (a section, never a frame); a report is a `DocCard` (title, first lines, actions). While work runs, `line` puts an `ExchangeSteps` in place of the line between the two speakers: one piece for each real step so far, a press opens them, a square stops the work. A card beside an exchange has the same ground, line and corners (`.k-exchange-card`) | `.k-glass.k-exchange`, `.k-exchange__part`, `.k-exchange__line`, `.k-exchange-card`, `.k-doccard` | `Exchange`, `ExchangePart`, `ExchangeSteps`, `DocCard` |
| Composer: the row a person types into, on the input glass: its tools before the text box, the text box (never narrower than `--k-control-min`), its tools after it, which move to a line of their own at its end when the row has no room | `.k-composer > .k-composer__text + .k-composer__tools` | |
| Skeleton: a quiet field in the room of something on its way (a picture's shape, or one line of text), no words in it; nothing moves when the thing comes | `.k-skeleton` | `Skeleton` |
| Picture: the picture of an answer, as wide as the words at most and never taller than the screen shows (`--k-picture-tallest`), a Skeleton of its size until it is there; a press opens it large | `.k-picture` | `Picture` |
| Key-value row | `.k-kv` | `KeyValue` |
| Windows over a full screen page: one centered column on a dimmed ground | `.k-layer > .k-layer__col` | `WindowLayer` |
| Full screen page with one sticky tool row (Back, title, actions, X) | `.k-deck-page > .k-deck-tools` | `DeckPage` |
| Saved deck grid: twelve columns at the saved places from the width the card size table holds at (`twelveFrom`); narrower, the cards flow in saved order into columns at least `column` px wide (one on a phone); cards of the chosen height | `.k-saved-grid > .k-saved-cell`, `[data-flow]` | `SavedGrid` |
| A saved card's body: its actions row (source line, buttons) keeps its room first, the content gets the rest; its figure may be drawn smaller (`figure`), and content that still does not fit shows the button that opens all of it (`whole`) | `.k-card-body > .k-card-content + .k-card-actions`, `[data-card-whole]` | `SavedCardBody` |
| Panel (window without a title bar) | `.k.k-panel > .k-in`, `buildPanel` | `Panel` |
| Buttons: main (gold), secondary, ghost; toggles with `aria-pressed` | `buildButton` | `Button` |
| Icon button (label required) | `buildIconButton` | `IconButton` |
| State chips: info, needs, done, failed, paused | `buildChip` | `Chip` |
| Field (label required) | `buildField` | `Field` |
| Compact choice from a short list (label required) | `.k-field.k-select` | `Select` |
| Number, label, title, row, meta, hint, note | `.k-num`, `.k-label`, `.k-title`, `.k-row`, `.k-meta` ... | `Num`, `Label`, `Title`, `Row`, `Meta` ... |
| Trend line | `watchSpark(canvas, values)` | `Spark` |
| Snap-grid window manager | `createDeck` | `Deck` |
| Toast, captions | `createToast`, `createCaptions` | `useKalmex().toast / .say` |
| Page layout | `.k-page`, `.k-section`, `.k-grid-2/4`, `.k-cluster`, `.k-bar`, `.k-hero`, `.k-foot` | `Page`, `Section`, `Grid`, `Cluster`, `Bar`, `Foot` |

## Interaction states (the rule)

Every interactive element (a button, a list or table row that opens something, a tab, a menu item, a
toggle, a card that opens a center) is a kit part on the `.k` base: on hover its corner ears connect and
its edge lights up, on press the fast light sweep runs before the action, and keyboard focus is a visible
ring. Static text, labels, status chips and disabled items get no effects. Screens never write a bare
`<button>` or a clickable `<div>`: they use `Button`, `IconButton`, `MenuItem`, `MenuFold` or a `TableRow`
with `onClick` (the app's tests refuse a bare click handler in a screen).

Spacing is the kit's too: controls stacked in a form, a group or a window body are `--k-gap-row` apart,
controls in a row `--k-gap-inline` apart, so two frames never touch.

### A small window about one thing (owner, 26 Dec 2026)

Every small window about one thing (a task, a fact, a question) has the same structure, and never a row of equal buttons:

1. **Head**: the name of the thing and the X. Where the name can be changed, a press on it changes it there (`rename`).
2. **Controls as rows**: what the person can choose stands there as it is now and is chosen with one press: `ValueLine`,
   `DayRow`, `HourRow`, `SwitchRow`, `FormRow`. A press is saved at once; when it is not saved, the old value comes back
   and one short word (`note`) says so. No button that first opens the choice, and no Save for a single press. What is
   read later (the hours that are taken) fills in without moving anything.
3. **Foot** (`WindowFoot`): at its start the quiet way out, at its end the one main button. What deletes is the bin
   (`remove`): it asks in its own place, and the answer that deletes stands at the other end, so a double press never
   deletes. Any other way out is a `QuietButton` (`away`). Going back is the X; it needs no button of its own.

No row of equal buttons, anywhere: one of several is `Picks` with a `Pick` a row; views to switch between are `Segments`; a decision is a
`WindowFoot` (quiet way out, one gold button); what else a card can do stands as small icons beside its one press.

What a person has to do outside Kalmex (at Google, in a terminal) is a `Guide` of `GuideStep`s: one start link, one press per
step in the words of the buttons there, and the text to copy or the field to fill right under its step.

The rows walk with the arrow keys (one Tab stop each) and choose with Enter or Space. Escape first ends what is open
inside the window (a name being typed, the exact fields, the question in the foot), then the window. In a list, a row's own
actions take the same foot without its line (`plain`).

Labels, titles and notes are plain text: no hover effect and no pointer cursor. A window body shows a
pointer only when the window opens a center. A choice of values (a country, a currency, a language, a
role) is one `Choice` control: the current value with an arrow, a searchable list on click; never a row
of toggles or a separate Change button. A form is `FormRow`s: every control starts at the label column's
end and fills the control column up to `--k-control-width`; nothing floats.

## Parts and rules every screen uses (the owner's testing, rounds 1 to 3)

These came from the owner using the test site. Every new screen and every session builds with them; the
older layout (big button grids, native selects, a Close only at the bottom, hand-made menus) is gone.

Parts:

| Need | Use | Never |
| --- | --- | --- |
| A window | `Window` with `onClose` (the X, always in view), `onBack` when it was opened from another window, and `short` (a short title for a phone) when the title is long | a Close button only at the bottom; a title that wraps on a phone |
| Items under each other (cards, messages, rows) | `Stack` (`as="ul"` for a list): `--k-gap-row` apart, no bullets | a bare `ul` or `div` with utility classes |
| A small window over the screen | `Dialog` (`onBack` when opened from another view); use `reading` for documents and results. The body scrolls between the title and actions | a hand-made modal or `<dialog>` |
| Windows over a full screen page | `WindowLayer` (one centered column on a dimmed ground) | a narrow strip at the edge |
| A full screen page with tools | `DeckPage`: one sticky tool row (Back, title, actions, X) spanning the side gutters | |
| A list of places or actions | `Menu` with `MenuItem` (icon, name, note; `disabled` when not usable now) and `MenuFold` (opens to show more) | a stack of big buttons |
| Rows of data that line up | `Table` with `TableRow` (`onClick` when the row opens something) | hand-aligned flex rows |
| A section title with its state and one action | `SectionHead` | a state chip on every row |
| A form | `FormRow`: a fixed label column, one control column, an action after the control, a note under it | labels and controls that float |
| Two short fields in one row (a city and its postal code) | `FormRow` with `split`: both inside the control column, under each other on a phone | two form rows side by side |
| A company or service in a list (AI keys, Connections, AI models) | `ProviderName` (its `ProviderMark` and the name; the mark is decorative) | a logo instead of the name |
| A choice of values (country, currency, zone, language, role, size) | `Choice`: the value and an arrow, a list in a popover right under (or above) its field, never over it; about eight rows, a longer list scrolls inside with its search line at the top; `icon` and focusable `aria-disabled` supported; the chosen row in focus (arrows, Page Up/Down, Home/End, Enter, Escape) | typed codes, a row of toggles, a separate Change button, a native `<select>` |
| A compact choice from a short list inside a row | `Select` | |
| A menu or list next to its control | `Popover` (placed by the kit, always wholly on screen) | a menu that runs off screen or scrolls |
| A Save that stays | `Actions` (sticky at the bottom of a scrolling window), or save at once and say "Saved" | a Save only at the end of a long form |
| An icon button | `IconButton` (label required); a click shows a brief press (about 120 ms) and the button stays in view; a button that opens something shows its pressed look while it is open (`aria-expanded`) | hiding, fading or shrinking a button because it was clicked |
| A password, key or other secret | `Field` with `type="password"` (it always has the one eye inside; `revealLabel` names it) | a separate Show button, a second eye |
| A 6-digit code | `CodeField` (six boxes, paste, the phone's suggestion; sends itself after the sixth digit) | a text field with a Confirm button |
| A label and its value | `KeyValue` | |

A row shows what a person needs to see and nothing that explains: no sentence, no label for the normal case. `icon` takes a mark (`ProviderMark`), `go` draws the note as what pressing the row does (Connect), `action` on a `MenuFold` puts one button beside the row for what needs the person (Reconnect); details stay inside the fold.

For a `MenuItem` with a long name next to a separate note, use `data-wrap-name` to wrap the name and keep the note visible. `data-wrap-value` applies to Choice values.

Text a person must read is whole at every screen size. Only a part the kit marks `data-k-truncate` may end its text in
"..." (or cut it after its lines), because the whole is one action away: today an `Exchange`'s question (two lines, the
whole on a tap) and a `DocCard`'s first lines (three, the whole document on Open); the mark counts on no other part. A figure in a table is never cut (`Table figures`). A part that scrolls sideways shows where it goes on: the edge with more beyond it fades over the cut column (`--k-more-fade`), so a word partly visible at an edge that clips or scrolls is a fault unless that edge carries the kit's fade. A reading area (an answer, a document) never shows
less than `--k-read-min` in height, or all of it when it is shorter. The chat's size guard
(`frontend/src/hud/chat2/exchangeChecks.mjs` `sizeCheck`) fails any other cut text and any shorter answer area.

A chosen answer is told by shape as well as colour: a toggle `Button` (`pressed`) shows an empty ring that becomes a
tick, with a heavier edge; a chosen or open menu row (`aria-current`) ends in a tick; a chosen tab is underlined. A
button that only opens something takes `aria-expanded`, never `pressed`.

Icons with one meaning each: `close` is only the window X; `trash` deletes; `dots` opens a menu; `plus`
adds; `back` goes back (and turns in right to left); `down` opens a choice or a fold, and `more` (a window's
More) is drawn the same way; `undo` takes back the last change; `reload` loads again. Numbers that must keep
their order inside right-to-left text ("2 x 1") are wrapped in a left-to-right isolate in the sentence.

Someone's data on a screen (a person's own words or e-mail, a chat's title, the model's answer, a stored record,
the business's name, figures and chosen places) is drawn through the one part `Data` (`<Data of="person">`, `"model"`
or `"business"`; `block` for an answer made of paragraphs), the only place the data marker `data-line-data` is
written. Parts that draw data take it too: `of` on `Markdown`, `data` on a `Choice` option, `titleData` on a `Window`.
Every other visible string is a line of the words files: a line is registered there, never wrapped in `Data`.

Rules (the "check" notes say what to look for; the browser checks that run them are not part of this source):

1. Controls never touch: stacked controls are `--k-gap-row` apart, controls in a row `--k-gap-inline` apart
   (check: no two interactive boxes, glow included, touch or overlap).
2. Hover, press and the pointer cursor only on real controls; labels, titles, notes and chips have none
   (check: no pointer or hover style on anything that is not a control). A screen never writes a bare
   `<button>` or a clickable `<div>` (`frontend/src/shell/ui/interactive.test.mjs`).
3. A popover, a corner menu or a dialog opens wholly inside the screen, sized to its content, with no
   scrollbar on the frame (a long dialog scrolls in its body and a Choice in its list), and the page never scrolls
   sideways; a popover lies right under or right above its own control, never over it (checks: overflowing, anchored).
4. Every window shows its X, in view and uncovered; a window opened from another shows Back (check).
5. Every word comes from the translation files, in every registered language; a raw key or an English
   sentence in another language fails (check, and `frontend/src/shell/i18n/hebrew.test.mjs` fails the build
   on a missing Hebrew sentence).
6. Languages come from the registry (`frontend/src/shell/i18n/registry.js`): only English is enabled now;
   Hebrew is fully built and switched off, and opens with `?lang=he` for the checks. A language choice lists
   only enabled languages. With only one enabled it still shows (the shell's `LanguageChoice`): the current
   language with the `globe` icon, a `Choice` with `aria-disabled` (the kit's disabled look, focusable, never
   opens) and the note "More languages coming soon" under it, named by the control's `aria-describedby`.
7. Nothing a customer sets is typed by hand; settings save visibly.
8. Nothing overlaps or cuts off at 1920x1080, 1366x768 and 390x844, in English and in Hebrew.
9. Every control in a window keeps `--k-inset-min` from the frame, the cut corners' diagonals included (check).
10. A window body never scrolls sideways and shows a scrollbar only when its content is taller (check).
11. A clicked button never hides, fades or moves: a brief pressed look, then it stays (check: a sample of
    buttons in every window and on the HUD is clicked and must stay above 0.9 opacity).

## Built in for everyone

- Text size 100% to 200% (`setPrefs({ textScale })`); sizes and grid rows grow with it.
- Calm high-contrast mode (`setPrefs({ calm: "on" })`, follows the device's more-contrast setting by
  default): solid glass, less glow, no moving lights, still waves, brighter text (WCAG AA measured).
- Reduced motion (follows the device; `setPrefs({ motion: "reduce" | "full" })`): nothing travels, the waves
  stand still after one frame.
- Keyboard: every action is a real button. Windows: focus the title, Enter, arrows move one cell, Shift and
  arrows resize, Enter drops, Escape puts it back; positions are announced.
- Screen readers: named windows and actions, live announcements, captions as a log region.
- Touch: icon buttons grow to 44px on phones and touch screens; windows stack in one column below
  `--k-deck-stack-below`.
- Windows high contrast (forced colors): plain system outlines replace the light.
- Language-ready: the kit's own words are in `src/js/i18n.js` (swap with `createMessages(pack)`); right to
  left mirrors the layout, the grid, the cut corners and the arrows (`setPrefs({ lang: "he" })` or `dir`).
- Settings and layouts are saved per person (browser storage by default; pass your own `storage`).

## Demo and tests

- Demo (the 7-window test screen and every part): open `demo/index.html` straight from disk.
- `npm test`: logic tests with Node's own test runner (no packages needed).
- `npm run test:browser`: the go / no-go checks in a real Chrome or Edge (needs `npm install` in this
  folder for the dev tools; set `KALMEX_BROWSER` to the browser if it is not found). Screenshots and
  measurements land in `test-results/`. Set `KALMEX_REFERENCE` to the built reference page
  (`kalmex-design.html`) to include the property-by-property comparison with it.

## Model text and saved documents

`Markdown` is the shared text-to-elements renderer for chat replies, cards and saved reports.
It supports headings 1-3, paragraphs, emphasis, lists, tables, quotes and fenced code.
HTML remains text. Only HTTP and HTTPS source links become anchors, labeled with the destination site.
Tables scroll inside their own focusable region. Pass `rules.sentenceEnds` from the language catalog
for flattened prose lists; `skipTitle` and `headingOffset` let a document supply its title once.

`Document` bounds the readable line length. `ListLink` provides a full native navigation row with
hover, focus, Space activation and a real address. `DocumentLink` is an inline navigation link.
`HistoryNav` keeps Back and Close available while the page scrolls. All are exported from `react`.

`layoutDocument` and `paintPage` (src/js/documentPages.js) lay a document out once, on the same markdown blocks, for
print, in A4 pages painted on a canvas in the `--k-print-*` colours: a picture is one page, a PDF all of them. A heading
stays with what follows it, a table's row is never cut in two, its head stands again on the next page, and its columns are
as wide as their words need.
Every line says its parts (bold, italic, a link) and whether it reads from the right; the app writes the words and the links over
the painted pages of a PDF from it. `inlineTokens` (src/js/markdown.js) is the one reading of inline markdown for the
screen, for print and for plain words.

## Glass (approved 16 Nov 2026)

Chat cards use `Panel glass`, a pending approval uses `Panel glass="gold"` or `Cluster glass="gold"`,
and composers use `Field glass="input"` or `.k-glass.k-glass--input` on their existing box.
Only these explicit surfaces change. Gold is pending approval only: a gold `tone` alone keeps cyan glass.

The light from the orb: the HUD puts the orb's state on its root once per change (`data-k-light`);
glass.css turns it into the light's colour, the energy and, while it needs you or writes, an opacity
animation of each panel's own `::after` layer. Each panel's geometry (`--edge-a`, `--lx`, `--ly`,
`--gx`, `--gy`, `--sx`, `--sy`, `--k-light-near`) is written only on resize, scroll or a new panel.
Nothing is written per frame. The orb's new ring (`orb-phase.css`) eases in CSS the same way.

| Tokens | Meaning |
|---|---|
| `--k-glass-radius`, `--k-glass-radius-input` | 22px card and 20px composer corners |
| `--k-glass-blur`, `--k-glass-body` | Approved backdrop filter and translucent body |
| `--k-glass-rim-width`, `--k-glass-rim-top` | Thin rim and top highlight |
| `--k-glass-light`, `--k-glass-inset`, `--k-glass-shadow` | Incident light, inset depth and shadow |
| `--k-glass-body-gold`, `--k-glass-shade` | The pending approval's body, the shadow cast away from the orb |
| `--k-glass-head`, `--k-glass-placeholder` | Table headers and hint text on the glass (4.5 to 1 measured) |
| `--k-light-cyan`, `--k-light-gold`, `--k-light-green` | The light's colour per orb state |
| `--k-orb-e`, `--k-orb-e-peak`, `--k-orb-u` | The orb's energy, its pulse top, the new ring's scale |
| `--k-orb-ring-a/b/c`, `--k-orb-halo`, `--k-orb-halo-outer`, `--k-orb-arc-c`, `--k-orb-arc-done`, `--k-orb-tick`, `--k-orb-tick-off` | The new ring's colours (chat-orb mock) |
| `--k-ease-approach`, `--k-ease-light` | The mock's exponential approach as CSS curves |

The filter-form `--k-glass-blur` is scoped to `.k-glass`; the existing numeric
window token remains unchanged. `--k-frame-blur` resolves that numeric value at
the root so buttons inside glass keep their original frost.
