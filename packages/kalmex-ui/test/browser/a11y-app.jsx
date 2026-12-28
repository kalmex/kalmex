import React, { StrictMode, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { KalmexProvider, Page, Section, Button, Field, Window, WindowLayer, Dialog, Choice, Actions, Cluster, Chip, KeyValue, Markdown } from '../../src/react/index.js';

function LayerContents({ onClose }) {
  const [next, setNext] = useState(false);
  return <Window id={next ? 'next-layer' : 'layer'} title={next ? 'Next layer' : 'Layer'} onClose={onClose}>
    <Button onClick={() => setNext(true)}>Inside layer</Button>
  </Window>;
}
function Probe() {
  const [windowOpen, setWindow] = useState(false);
  const [dialog, setDialog] = useState(false);
  const [layer, setLayer] = useState(false);
  const [typed, setTyped] = useState(false);
  const [value, setValue] = useState('one');
  return <KalmexProvider><Page><Section title="Accessibility">
    <Button onClick={() => setWindow(true)}>Open window</Button>
    <Button onClick={() => setDialog(true)}>Open dialog</Button>
    <Button onClick={() => setLayer(true)}>Open layer</Button>
    <Button onClick={() => setTyped(true)}>Open typed dialog</Button>
    {layer && <WindowLayer><LayerContents onClose={() => setLayer(false)} /></WindowLayer>}
    {windowOpen && <Window id="probe" title="Window" onClose={() => setWindow(false)}><Button>Inside window</Button>
      {Array.from({ length: 24 }, (_, i) => <Field key={i} label={`Field ${i + 1}`} name={`field-${i}`} />)}
    </Window>}
    {dialog && <Dialog id="dialog" title="Dialog" onClose={() => setDialog(false)}>
      <Choice label="Pick a value" value={value} onChange={setValue} options={[{ value: 'one', label: 'One' }, { value: 'two', label: 'Two' }]} />
      <Button>After choice</Button>
    </Dialog>}
    {typed && <Dialog id="typed" title="Typed dialog" onClose={() => setTyped(false)}>
      <Field label="Typed value" name="typed" autoFocus />
    </Dialog>}
  </Section></Page></KalmexProvider>;
}
function LongWindow({ mode }) {
  const title = 'Account '.repeat(6) + 'x'.repeat(256)
  const frame = { id: mode, title, onBack() {}, onClose() {} }
  const text = <>
    <Chip>{'x'.repeat(190)}</Chip>
    <KeyValue label="Address">{'x'.repeat(190)}</KeyValue>
    <Markdown of="model" text={'A long answer. '.repeat(1333) + 'End.'} />
    <span data-end="">Last paragraph</span>
  </>
  const buttons = <><Button>Save</Button><Button>Cancel</Button></>
  if (mode === 'question') return <Dialog {...frame}><form>{text}<Cluster>{buttons}</Cluster></form></Dialog>
  if (mode === 'reading') return <Dialog {...frame} reading>{text}<Actions>{buttons}</Actions></Dialog>
  const win = <Window {...frame}>{text}<Actions>{buttons}</Actions></Window>
  if (mode === 'layer') return <WindowLayer><div>{win}</div></WindowLayer>
  if (mode === 'screen') return <Page screen><Section title="Workspace">{win}</Section></Page>
  return win
}
const mode = location.search.slice(1)
createRoot(document.getElementById('root')).render(<StrictMode>{mode
  ? <KalmexProvider><LongWindow mode={mode} /></KalmexProvider>
  : <Probe />}</StrictMode>);
