// A small React screen built only from the kit's React parts, used by react.test.mjs.
import { StrictMode, useState } from "react";
import { createRoot } from "react-dom/client";
import { renderToStaticMarkup } from "react-dom/server";
import {
  KalmexProvider, useKalmex, StageBackground, Window, Panel, Button, IconButton, Chip, Field, Meta,
  Up, Hint, Section, Stack, Cluster, Bar, Page, SectionHead, Text
} from "../../src/react/index.js";

function Screen() {
  const { toast } = useKalmex();
  const [sent, setSent] = useState(0);
  window.sent = sent;
  return (
    <Page>
      <Section label="React" title="The parts in React">
        <Bar><Hint>A day</Hint><Button variant="ghost">Today</Button></Bar>
        <Stack>
          <Window id="tasks" title="Tasks" more="A task can repeat."><Cluster><Up>3 done</Up><Chip state="needs">1 needs you</Chip></Cluster></Window>
          <Window id="mail" title="Mail"><Cluster><Text>One message</Text><Meta>11:00</Meta></Cluster></Window>
        </Stack>
      </Section>
      <Panel>
        <Cluster>
          <Button variant="main" icon="open" onClick={() => setSent((n) => n + 1)}>Send</Button>
          <Button>Save</Button>
          <IconButton label="Notice" icon="talk" onClick={() => toast("Saved")} />
        </Cluster>
        <Cluster><Chip>In work</Chip><Chip state="done">Done</Chip><Chip state="failed">Failed</Chip></Cluster>
        <Field label="Ask Kalmex" placeholder="Ask Kalmex" autoComplete="off" enterKeyHint="send" className="not-passed" />
      </Panel>
    </Page>
  );
}

createRoot(document.getElementById("root")).render(
  <StrictMode>
    <KalmexProvider>
      <StageBackground />
      <Screen />
    </KalmexProvider>
  </StrictMode>
);

window.sectionHeadMarkup = renderToStaticMarkup(
  <SectionHead title={"W".repeat(200)} note={"N".repeat(200)} action={<Button variant="ghost">Remove</Button>} />
);
