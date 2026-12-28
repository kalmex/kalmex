// A flow chart of steps: one step under the other, steps that ran side by side beside each other, lines that part and
// meet again. It draws and says nothing itself: rows, words and times come from the screen.
//
//   rows    [{ key, label?, nodes: [{ key, icon, title, note?, time?, state, name }] }]
//           state: running | done | failed | stopped | waiting; name: what a screen reader says; label: drawn above a
//           row of more than three (its steps then stand in one frame, so no line crosses another)
//   picked  the key of the opened step; onPick(node) on a press; controls: the id of what a press opens
//   live    steps arrive while the chart is watched, so a new one draws itself in
import { Icon } from './parts.jsx'

const ACROSS = 3
const middle = (i, n) => ((i + 0.5) / n) * 100
const curve = (from, to) => `M${from},0 C${from},11 ${to},9 ${to},20`

function Lines({ from, to, running }) {
  const paths = from > 1 && to > 1 ? [[50, 50]]
    : from > 1 ? Array.from({ length: from }, (_, i) => [middle(i, from), 50])
      : Array.from({ length: to }, (_, i) => [50, middle(i, to)])
  return (
    <svg className="k-flow__lines" viewBox="0 0 100 20" preserveAspectRatio="none" aria-hidden="true" focusable="false">
      {paths.map(([a, b], i) => <g key={i}>
        <path className="k-flow__line" d={curve(a, b)} />
        {running[from > 1 ? 0 : i] ? <path className="k-flow__light" d={curve(a, b)} /> : null}
      </g>)}
    </svg>
  )
}

function Node({ node, picked, onPick, controls }) {
  return (
    <button type="button" className="k-flow__node" data-state={node.state} data-flow-node={node.key} aria-label={node.name}
      aria-expanded={picked ? 'true' : 'false'} aria-controls={picked ? controls : undefined} onClick={() => onPick(node)}>
      <span className="k-flow__icon"><Icon name={node.icon} /></span>
      <span className="k-flow__words">
        <span className="k-flow__title">{node.title}</span>
        {node.note ? <span className="k-flow__note" data-line-data={node.of || undefined} dir={node.of ? "auto" : undefined}>{node.note}</span> : null}
      </span>
      {node.time ? <span className="k-flow__time">{node.time}</span> : null}
    </button>
  )
}

export function FlowChart({ rows, label, picked, onPick, controls, live = false }) {
  // a row of many is one frame: the lines meet the frame, not each step in it
  const across = rows.map(r => (r.nodes.length > ACROSS ? 1 : r.nodes.length))
  return (
    <ol className="k-flow" aria-label={label} data-live={live ? 'true' : undefined}>
      {rows.map((row, i) => (
        <li key={row.key} className="k-flow__row">
          {i ? <Lines from={across[i - 1]} to={across[i]} running={across[i] === 1
            ? [row.nodes.some(n => n.state === 'running')] : row.nodes.map(n => n.state === 'running')} /> : null}
          <div className="k-flow__nodes" data-many={row.nodes.length > ACROSS ? 'true' : undefined} data-across={Math.min(row.nodes.length, ACROSS)}
            role={row.nodes.length > 1 ? 'group' : undefined} aria-label={row.nodes.length > 1 ? row.label : undefined}>
            {row.nodes.length > ACROSS && row.label ? <span className="k-flow__label" aria-hidden="true">{row.label}</span> : null}
            {row.nodes.map(n => <Node key={n.key} node={n} picked={picked === n.key} onPick={onPick} controls={controls} />)}
          </div>
        </li>
      ))}
    </ol>
  )
}
