import { StrictMode, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { Button, DayRow, Dialog, Field, HourRow, KalmexProvider, Page, QuietButton, Section, Stack, SwitchRow, ValueLine, WindowFoot } from '../../src/react/index.js';

const DAYS = [26, 27, 28, 29, 30, 31, 1].map((number, i) => ({ value: 'd' + number, name: ['Sat', 'Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri'][i], number, label: 'Day ' + number, today: !i }));
const HOURS = ['08', '09', '10', '11', '12', '13', '14', '15', '16', '17', '18', '19'].map((name) => ({ value: name, name, label: name + ':00', taken: name === '09' }));

function One() {
  const [open, setOpen] = useState(false);
  const [name, setName] = useState('Prepare the release');
  const [day, setDay] = useState('d27');
  const [hour, setHour] = useState(null);
  const [exact, setExact] = useState(false);
  const [on, setOn] = useState(false);
  const log = (what) => { (window.did ||= []).push(what); };
  return <Page><Section title="Small window">
    <Button onClick={() => setOpen(true)}>Open</Button>
    {open ? <Dialog id="one" title={name} titleData="person" rename={{ label: 'Name', maxLength: 200, onRename: (next) => { log('name ' + next); setName(next); } }} onClose={() => setOpen(false)}>
      <Stack>
        <ValueLine value={day + (hour ? ', ' + hour : '')} label="Exact" open={exact} onToggle={setExact} note="Not saved"><Field label="Exact day" autoFocus /></ValueLine>
        <DayRow first label="Day" days={DAYS} value={day} onPick={(next) => { log(next); setDay(next); }} />
        <HourRow label="Hour" hours={HOURS} value={hour} onPick={(next) => { log(next); setHour(next); }} />
        <SwitchRow label="Add to calendar" checked={on} onChange={(next) => { log(next); setOn(next); }} note={<a href="#there">There</a>} />
        <SwitchRow label="Held" disabled onChange={() => log('never')} />
        <WindowFoot remove={{ label: 'Delete', ask: 'Delete?', yes: 'Delete', no: 'Keep', onConfirm: () => log('deleted') }}>
          <Button variant="main" icon="check">Mark done</Button></WindowFoot>
        <WindowFoot plain away={<QuietButton icon="trash">Forget</QuietButton>}><Button>Correct</Button></WindowFoot>
      </Stack>
    </Dialog> : null}
  </Section></Page>;
}
createRoot(document.getElementById('root')).render(<StrictMode><KalmexProvider person="small"><One /></KalmexProvider></StrictMode>);
