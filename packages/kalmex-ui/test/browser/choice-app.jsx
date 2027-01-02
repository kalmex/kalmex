// Choices at the top, the middle and the bottom of the screen, used by choice.test.mjs: a long
// searchable list and a short list.
import React, { StrictMode, useState } from "react";
import { createRoot } from "react-dom/client";
import { KalmexProvider, Choice, Page, Panel, Stack } from "../../src/react/index.js";

const LONG = Array.from({ length: 40 }, (_, i) => ({ value: `v${i}`, label: `Industry ${i + 1}` }));
const SHORT = [{ value: "a", label: "On" }, { value: "b", label: "Off" }];

function One({ id, options, start, top }) {
  const [v, setV] = useState(start);
  return (
    <div style={{ position: "absolute", top, insetInline: 16 }}>
      <Choice label={`Choice ${id}`} value={v} options={options} onChange={setV} searchLabel="Find" data-testid={id} />
    </div>
  );
}

createRoot(document.getElementById("root")).render(
  <StrictMode>
    <KalmexProvider person="tester">
      <One id="top-long" options={LONG} start="v5" top="20px" />
      <One id="mid-short" options={SHORT} start="a" top="45%" />
      <One id="low-long" options={LONG} start="v30" top="calc(100% - 140px)" />
    </KalmexProvider>
  </StrictMode>
);
