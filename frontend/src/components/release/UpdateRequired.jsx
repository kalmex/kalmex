// "Please update Kalmex": what an app below the server's minimum version shows instead of breaking
// . Built only from the interface kit's parts (packages/kalmex-ui, through lib/kit.js): no
// colors, styles or shapes of its own. Loaded only when needed.
//
// It speaks the person's language (the app's language, else the browser's; English and Hebrew today) and
// runs right to left in Hebrew, on its own part of the page: it never changes the page's or the person's
// kit settings. The words come from the server when it answered in that language (services/app_version.py),
// so they can change without an app update.
import { useMemo } from 'react'
import { Data, Page, Section, Panel, Lead, Note, Button, Chip, Cluster, StageBackground, useKitFrames } from '../../lib/kit'
import { languageCandidates, pickLanguage, updateWords } from './updateWords'

export { updateWords } from './updateWords'

export default function UpdateRequired({ answer = {}, onUpdate, lang: forced }) {
  const lang = useMemo(() => forced || pickLanguage(languageCandidates()), [forced])
  const words = updateWords(answer, lang)
  const frames = useKitFrames()
  const update = () => {
    if (onUpdate) return onUpdate(answer)
    if (answer.update_url) window.location.assign(answer.update_url)
    else window.location.reload()
  }
  return (
    <div ref={frames} lang={words.lang} dir={words.dir} data-screen="update-required">
      <StageBackground />
      <Page screen>
        <Section label={words.label} titleId="update-required-title"
          title={words.served.title ? <Data of="business">{words.served.title}</Data> : words.title}>
          <Panel role="status" aria-live="assertive">
            <Cluster>
              <Chip state="needs">{words.chip}</Chip>
            </Cluster>
            <Lead>{words.served.message ? <Data of="business">{words.served.message}</Data> : words.message}</Lead>
            <Cluster>
              <Button variant="main" onClick={update}>{words.action}</Button>
            </Cluster>
            {words.versions ? <Note>{words.versions}</Note> : null}
          </Panel>
        </Section>
      </Page>
    </div>
  )
}
