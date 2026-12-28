// A sign-in screen: the same orb page as the log-in (hud/entrance/OrbGate.jsx): label, title and lead on top, the
// rows inside the disc, the language in the corner. With onSubmit the rows are a form (Enter submits).
import OrbGate from '../../hud/entrance/OrbGate.jsx'
import { LanguageSwitch } from './pieces.jsx'

export function AuthScreen({ label, title, lead, aside, onSubmit, formRef, describedBy, busy, error, folding, onFolded, children }) {
  return <OrbGate label={label} title={title} lead={lead} aside={aside} onSubmit={onSubmit} formRef={formRef} describedBy={describedBy} busy={busy} error={error} folding={folding} onFolded={onFolded}
    language={<LanguageSwitch />}>{children}</OrbGate>
}
