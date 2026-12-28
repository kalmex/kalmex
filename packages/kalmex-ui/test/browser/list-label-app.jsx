// The kit's List with bold labels, used by list-label.test.mjs: lines the way the chat's list card writes them
// (inlineMarkdown of "**Label:** text"), plain lines through List and the same plain lines as bare markup (the
// markup List wrote before its lines had a wrapper), in a box that breaks words anywhere, like the chat's text.
import React from "react";
import { createRoot } from "react-dom/client";
import { flushSync } from "react-dom";
import { List } from "../../src/react/parts.jsx";
import { inlineMarkdown } from "../../src/react/Markdown.jsx";

export const LONG_WORD = "Supercalifragilisticexpialidociousnesses";   // 40 characters, one word
const TEXT = "looks things up on the web, reads the pages and the files you give it, and tells you what it found " +
  "with the links, the numbers and the dates written out in full so nothing has to be guessed later.";
export const LABELS = ["Files:", "Your business records:", LONG_WORD + ":"];
const PLAIN = ["One short line", TEXT, "Item 1: 42"];

function Box({ id, width, dir, children }) {
  return <div id={id} dir={dir} style={{ inlineSize: width, overflowWrap: "anywhere", marginBlock: 12 }}>{children}</div>;
}

function Screen({ dir, width }) {
  return (
    <div>
      <Box id="labels" width={width} dir={dir}>
        <List>{LABELS.map((l) => <li key={l} dir="auto">{inlineMarkdown(`**${l}** ${TEXT}`)}</li>)}</List>
      </Box>
      <Box id="ordered" width={width} dir={dir}>
        <List>{LABELS.map((l, i) => <li key={l} dir="auto">{`${i + 1}. `}{inlineMarkdown(`**${l}** ${TEXT}`)}</li>)}</List>
      </Box>
      <Box id="plain-react" width={width} dir={dir}>
        <List>{PLAIN.map((p) => <li key={p}>{p}</li>)}</List>
        <List no>{PLAIN.map((p) => <li key={p}>{p}</li>)}</List>
      </Box>
      <Box id="plain-raw" width={width} dir={dir}>
        <ul className="k-list">{PLAIN.map((p) => <li key={p}>{p}</li>)}</ul>
        <ul className="k-list k-list--no">{PLAIN.map((p) => <li key={p}>{p}</li>)}</ul>
      </Box>
      <Box id="baseline" width={width} dir={dir}>
        <List><li><span data-probe="" style={{ display: "inline-block", inlineSize: 0, blockSize: 0 }} />One short line</li></List>
      </Box>
    </div>
  );
}

const root = createRoot(document.getElementById("root"));
window.__render = ({ dir, width }) => { flushSync(() => root.render(<Screen dir={dir} width={width} />)); };
