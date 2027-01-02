// "Please update Kalmex": what a page below the server's minimum version shows instead of breaking. Built only from the
// interface kit's parts (packages/kalmex-ui, through lib/kit.js): no colors, styles or shapes of its own. The server's own title and message win over the words files, so a release can say more about itself.
import { useTranslation } from 'react-i18next'
import { Data, Page, Section, Panel, Lead, Note, Button, Chip, Cluster, StageBackground, useKitFrames } from '../../lib/kit'

export default function UpdateRequired({ answer = {} }) {
  const { t } = useTranslation()
  const frames = useKitFrames()
  return (
    <div ref={frames} data-screen="update-required">
      <StageBackground />
      <Page screen>
        <Section label={t('app.name')} titleId="update-required-title"
          title={answer.title ? <Data of="business">{answer.title}</Data> : t('update.title')}>
          <Panel role="status" aria-live="assertive">
            <Cluster>
              <Chip state="needs">{t('update.chip')}</Chip>
            </Cluster>
            <Lead>{answer.message ? <Data of="business">{answer.message}</Data> : t('update.message')}</Lead>
            <Cluster>
              <Button variant="main" onClick={() => window.location.reload()}>{t('update.action')}</Button>
            </Cluster>
            {answer.minimum_version ? <Note>{t('update.versions', { have: answer.version, need: answer.minimum_version })}</Note> : null}
          </Panel>
        </Section>
      </Page>
    </div>
  )
}
