// Not found, not configured, and the screen shown when a screen crashes: never a blank page.
import { Component } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router-dom'
import { Page, Section, Panel, Text, Button, Cluster, StageBackground, WindowFoot, QuietButton } from '@kalmex/ui/react'
import { i18next } from '../i18n/index.js'
import { carryWriting } from '../../lib/pageFile.js'

export function NotFound() {
  const { t } = useTranslation()
  const navigate = useNavigate()
  return (
    <Page screen>
      <Section label={t('app.notFound.label')} title={t('app.notFound.title')}>
        <Panel>
          <Text>{t('app.notFound.body')}</Text>
          <Cluster><Button variant="main" onClick={() => navigate('/', { replace: true })}>{t('app.notFound.home')}</Button></Cluster>
        </Panel>
      </Section>
    </Page>
  )
}

export function NotConfigured() {
  const { t } = useTranslation()
  return (
    <>
      <StageBackground />
      <Page screen>
        <Section label={t('app.name')} title={t('app.notConfigured.title')}>
          <Panel><Text>{t('app.notConfigured.body')}</Text></Panel>
        </Section>
      </Page>
    </>
  )
}

/** Catches a crash anywhere below it and shows a calm kit screen with a way out. */
export class ErrorBoundary extends Component {
  constructor(props) { super(props); this.state = { failed: false } }
  static getDerivedStateFromError() { return { failed: true } }
  componentDidCatch(error, info) {
    // kept for the developer console; the person sees the screen below
    console.warn('[kalmex] screen error', error, info && info.componentStack)
  }
  render() {
    if (!this.state.failed) return this.props.children
    const t = i18next.t.bind(i18next)
    return (
      <>
      <StageBackground />
      <Page screen>
        <Section label={t('app.error.label')} title={t('app.error.title')}>
          <Panel>
            <Text>{t('app.error.body')}</Text>
            <WindowFoot plain away={<QuietButton onClick={() => { carryWriting(); location.href = '/' }}>{t('app.error.home')}</QuietButton>}>
              <Button variant="main" onClick={() => { carryWriting(); location.reload() }}>{t('app.error.reload')}</Button>
            </WindowFoot>
          </Panel>
        </Section>
      </Page>
      </>
    )
  }
}
