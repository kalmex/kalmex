import React, { StrictMode, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import { Button, Choice, Dialog, KalmexProvider, List, Menu, MenuFold, MenuItem, Popover, Window } from "../../src/react/index.js";

const options = ["One", "Two", "Three", "Four", "Five"].map((label) => ({ label, value: label }));
const actions = options.slice(0, 3);

function Probe() {
  const anchor = useRef(null);
  const [open, setOpen] = useState(false);
  const [chosen, setChosen] = useState("");
  const rows = (prefix, pick) => actions.map(({ label }) => (
    <MenuItem key={label} data-option={label} onClick={() => pick(prefix + " " + label)}>{label}</MenuItem>
  ));
  return <KalmexProvider>
    <output data-picked>{chosen}</output>
    <Button data-before>Before</Button>
    <Choice label="Short choice" data-picker="short" value="" options={actions} onChange={(v) => setChosen("short " + v)} />
    <Choice label="Searchable choice" data-picker="search" value="Two" options={options} searchAfter={3} onChange={(v) => setChosen("search " + v)} />
    <Choice label="Rolling choice" data-picker="roll" value="Two" options={options} roll={3} onChange={(v) => setChosen("roll " + v)} />
    <Button ref={anchor} data-picker="popover" onClick={() => setOpen(true)}>Action menu</Button>
    {open && <Popover anchor={anchor.current} label="Action menu" onClose={() => setOpen(false)}>
      <Menu label="Actions">{rows("popover", (v) => { setChosen(v); setOpen(false); })}</Menu>
    </Popover>}
    <Menu label="Disclosures">
      <MenuFold title="Action fold" data-picker="fold">
        <Menu label="Fold actions">{rows("fold", setChosen)}</Menu>
      </MenuFold>
      <MenuFold title="Static fold" data-static-fold><List><li>A detail</li></List></MenuFold>
    </Menu>
    <Button data-after>After</Button>
    <Hosts />
  </KalmexProvider>;
}

// A fold inside a closable kit Window and inside a Dialog: Escape on the fold must close only the fold.
function Hosts() {
  const [win, setWin] = useState(true);
  const [dialog, setDialog] = useState(false);
  const fold = (where) => <Menu label={`${where} menu`}>
    <MenuFold title={`${where} fold`} data-host-fold={where}>
      <Menu label={`${where} fold actions`}><MenuItem data-host-row={where} onClick={() => {}}>Inside {where}</MenuItem></Menu>
    </MenuFold>
  </Menu>;
  return <>
    {win ? <Window id="host-window" title="Host window" data-host="window" onClose={() => setWin(false)}>{fold("window")}</Window> : null}
    <Button data-open-dialog onClick={() => setDialog(true)}>Open dialog</Button>
    {dialog ? <Dialog id="host-dialog" title="Host dialog" data-host="dialog" onClose={() => setDialog(false)}>{fold("dialog")}</Dialog> : null}
  </>;
}
createRoot(document.getElementById("root")).render(<StrictMode><Probe /></StrictMode>);
