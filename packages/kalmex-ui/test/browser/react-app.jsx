// A small React screen built only from the kit's React parts, used by react.test.mjs.
import React, { StrictMode, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import { renderToStaticMarkup } from "react-dom/server";
import {
  KalmexProvider, useKalmex, StageBackground, Deck, Window, Panel, Button, IconButton, Chip, Field, Num, Row, Meta,
  Up, Hint, Section, Cluster, Bar, Spark, Page, SectionHead
} from "../../src/react/index.js";
import { buildWindow } from "../../src/js/index.js";

const WINDOWS = [
  { id: "money", title: "Money", center: "Money center", x: 0, y: 0, w: 5, h: 2, more: "Up 12% on last month." },
  { id: "needs", title: "Needs you", center: "Action center", tone: "gold", x: 5, y: 0, w: 4, h: 2, more: "Drafts in your voice." },
  { id: "leads", title: "Leads", center: "Leads center", x: 9, y: 0, w: 3, h: 2 },
  { id: "today", title: "Today", center: "Calendar", x: 0, y: 2, w: 5, h: 4 },
  { id: "insight", title: "Insight", center: "Insights", x: 5, y: 2, w: 7, h: 2 },
  { id: "loops", title: "Loops", center: "Loops center", x: 5, y: 4, w: 4, h: 2 },
  { id: "inbox", title: "Inbox", center: "Inbox center", x: 9, y: 4, w: 3, h: 2 }
];

function Screen() {
  const k = useKalmex();
  const deck = useRef(null);
  const [opened, setOpened] = useState([]);
  const [sent, setSent] = useState(0);
  window.__react = { k, deck, opened, sent };
  return (
    <Page>
      <Section label="React" title="The same parts in React">
        <Bar><Hint>Drag a title bar</Hint><Button variant="ghost" onClick={() => deck.current.reset()}>Reset layout</Button></Bar>
        <Deck ref={deck} screen="react" person="tester" layout={WINDOWS.map(({ id, x, y, w, h }) => ({ id, x, y, w, h }))}
          onOpen={(id) => setOpened((o) => [...o, id])} onSaved={() => k.toast("Layout saved")}>
          {WINDOWS.map((w) => (
            <Window key={w.id} id={w.id} title={w.title} center={w.center} tone={w.tone} more={w.more}>
              {w.id === "money" ? <><Num value="48,200" unit="cash" /><Spark values={[31, 33, 32, 35, 48.2]} label="Cash rising" /></> : null}
              {w.id === "loops" ? <Row><Up>+3,240 this month</Up><Chip state="needs">1 needs you</Chip></Row> : null}
              {w.id === "today" ? <Row><Meta start>11:00</Meta><b>Club manager</b></Row> : null}
            </Window>
          ))}
        </Deck>
      </Section>
      <Panel>
        <Cluster>
          <Button variant="main" icon="open" onClick={() => setSent((n) => n + 1)}>Approve and send</Button>
          <Button>Open Money center</Button>
          <Button variant="ghost">Later</Button>
          <IconButton label="Talk to Kalmex" icon="talk" onClick={() => k.say("I'm listening.")} />
        </Cluster>
        <Cluster><Chip>In work</Chip><Chip state="done">Done</Chip><Chip state="failed">Failed</Chip></Cluster>
        <Field label="Tell Kalmex" placeholder="Chase the 3 unpaid invoices" autoComplete="off" enterKeyHint="send" className="not-passed" />
      </Panel>
    </Page>
  );
}

// markup parity: the React Window and the plain-script buildWindow make the same structure
function shape(node) {
  if (node.nodeType !== 1) return null;
  const keep = ["class", "id", "type", "aria-labelledby", "aria-label", "aria-controls", "aria-expanded", "aria-pressed", "aria-hidden", "tabindex", "hidden", "data-k-id", "data-k-more", "data-k-open"];
  const attrs = keep.filter((a) => node.hasAttribute(a)).map((a) => `${a}=${node.getAttribute(a)}`).join(" ");
  const kids = [...node.childNodes].map(shape).filter(Boolean);
  return `<${node.tagName.toLowerCase()} ${attrs}>${kids.join("")}</>`;
}
const spec = { id: "money", title: "Money", center: "Money center", more: "Up 12%." };
const a = document.createElement("div");
a.innerHTML = renderToStaticMarkup(<Window id="money" title="Money" center="Money center" more="Up 12%." movable />);
const b = buildWindow(spec);
window.__parity = { react: shape(a.firstChild), plain: shape(b) };

createRoot(document.getElementById("root")).render(
  <StrictMode>
    <KalmexProvider person="tester">
      <StageBackground />
      <Screen />
    </KalmexProvider>
  </StrictMode>
);

window.__sectionHeadMarkup = renderToStaticMarkup(
  <SectionHead title={"W".repeat(200)} note={"N".repeat(200)} action={<Button variant="ghost">Remove</Button>} />
);
