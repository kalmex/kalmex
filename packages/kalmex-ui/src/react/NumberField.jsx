import { Field } from './parts.jsx'

// Keep intermediate input (including an unfinished decimal) until validation.
export function NumberField({ value, onChange, min, max, step = 1, ...props }) {
  const numeric = value !== '' && value != null && Number.isFinite(Number(value))
  function adjust(event) {
    if (!['ArrowUp', 'ArrowDown'].includes(event.key) || event.target.readOnly) return
    event.preventDefault()
    const next = (numeric ? Number(value) : 0) + (event.key === 'ArrowUp' ? step : -step)
    onChange(String(Math.min(max ?? Infinity, Math.max(min ?? -Infinity, Number(next.toFixed(10))))))
  }
  return <Field {...props} type="text" role="spinbutton" inputMode="decimal" value={value ?? ''}
    aria-valuemin={min} aria-valuemax={max} aria-valuenow={numeric ? Number(value) : undefined}
    onKeyDown={adjust} onChange={event => onChange(event.target.value)} />
}
