// A clickable TableRow holding a control that opens a Dialog, used by row-click.test.mjs: the shape of the Customers
// list (a row opens the edit form, its trash button opens a confirm dialog). The page counts what reached the row.
import React, { useState } from "react";
import { createRoot } from "react-dom/client";
import { Button, Dialog, IconButton, Table, TableRow } from "../../src/react/parts.jsx";

window.rowClicks = 0;
window.confirmed = 0;

function Trash() {
  const [open, setOpen] = useState(false);
  return <span>
    <IconButton icon="trash" vanish={false} label="Remove" data-testid="trash" onClick={() => setOpen(true)} />
    {open && <Dialog id="confirm" title="Remove this row?" onClose={() => setOpen(false)}>
      <Button variant="main" data-testid="confirm" onClick={() => { window.confirmed += 1; setOpen(false); }}>Remove</Button>
    </Dialog>}
  </span>;
}

function Screen() {
  return <Table head={["Name", ""]}>
    <TableRow data-testid="row" onClick={() => { window.rowClicks += 1; }}>
      <span data-testid="cell">Dana</span>
      <Trash />
    </TableRow>
  </Table>;
}

createRoot(document.getElementById("root")).render(<Screen />);
