// The failing part of a request, drawn inside the request's one exchange window as a kit ExchangePart with no frame of
// its own (FailedCard: the red label, the state chip, the plain words, Retry (secondary) and Remove (ghost) where the
// look of its place gives them, outgoing.js).
import { Bar, Chip, ExchangePart, Label, Stack, Text } from '../../../lib/kit.js'

/** The error card: `words` its plain line, `chip` the state words, `children` its buttons and extra lines. */
export function FailedCard({ words, chip, children, ...rest }) {
  return (
    <ExchangePart kind="failed" aria-label={chip} {...rest}>
      {/* the request's record says it failed: a state of the record, read politely (a refusal of the person's own
          action is the shared refusal part, an alert) */}
      <Stack role="status">
        <Bar><Label tone="bad">{words.title}</Label><Chip state="failed">{chip}</Chip></Bar>
        <Text>{words.text}</Text>
        {children}
      </Stack>
    </ExchangePart>
  )
}
