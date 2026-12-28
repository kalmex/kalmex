// The mover's notices: a model setting of this
// person (a chat's pick, their own default; the business default for owners and admins) was on a model its provider
// retired, so it was cleared and the kind now runs on the next model of the order. Each says so once: its close
// button marks it seen (POST /models/moves/{id}/seen) and the view is read again. Kalmex's own pick moved the same way
// has nothing to close: it is said while the catalogue still names the retired model. Shown in the full menu and the
// quick select, from GET /models only (services/ai/model_view.py `moved`).
import { useTranslation } from 'react-i18next'
import { Data, Bar, IconButton, Note, Stack } from '@kalmex/ui/react'
import { movedLines } from './modelChoice.js'

export function MovedNotes({ view, here = false, busy = false, onSeen }) {
  const { t } = useTranslation()
  const lines = movedLines(t, view, { here })
  if (!lines.length) return null
  return (
    <div data-testid="models-moved">
      <Stack>
        {lines.map((m, i) => (
          <div key={m.id || `${m.kind}:${i}`} data-moved={m.level} data-moved-kind={m.kind} data-wrap-name="">
            <Bar>
              <Note><Data of="business">{m.text}</Data></Note>
              {m.id && onSeen ? <IconButton icon="close" label={t('models.line.closeMoved')} disabled={busy}
                onClick={() => onSeen(m.id)} data-testid="models-moved-close" /> : null}
            </Bar>
          </div>
        ))}
      </Stack>
    </div>
  )
}
