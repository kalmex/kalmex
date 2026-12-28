// The kit's parts that take more than children, as the unit tests' stand-ins of the kit draw them: a foot with its quiet way out, choices as
// rows, views in one bar, a guide. One text for every stand-in, so a new part is taught once. The template needs `createElement`.
export const NEW_PARTS = ['WindowFoot', 'QuietButton', 'Picks', 'Pick', 'Segments', 'Segment', 'Guide', 'GuideStep', 'GuideCopy']
export const newParts = `
  const press = ({ children, on, tab, note, icon, label, variant, compact, vanish, ...rest }) =>
    createElement('button', { ...rest, ...(label ? { 'aria-label': label } : {}), ...(on === undefined ? {} : { 'aria-pressed': !!on }), 'data-kit': 'Button' }, children, note ? createElement('small', null, note) : null)
  export const QuietButton = press, Pick = press, Segment = press
  export const WindowFoot = ({ children, away, remove, plain, ...rest }) => createElement('footer', { ...rest, 'data-kit': 'WindowFoot' },
    remove ? createElement('button', { 'aria-label': remove.label, disabled: remove.disabled, onClick: remove.onConfirm, 'data-kit': 'Button' }, remove.text) : away, children)
  const box = ({ children, label, tabs, ...rest }) => createElement('div', { role: 'group', ...(label ? { 'aria-label': label } : {}), ...rest }, children)
  export const Picks = box, Segments = box
  export const Guide = ({ children }) => createElement('ol', null, children)
  export const GuideStep = ({ text, children }) => createElement('li', null, String(text).replaceAll('*', ''), children)
  export const GuideCopy = ({ children, action }) => createElement('div', null, children, action)`
