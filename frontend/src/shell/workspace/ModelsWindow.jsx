import { refusal, refusalOf } from '../backend/refusal.js'
import { Fragment, useEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Data, Window, Hint, Button, Cluster, Note, Table, TableRow, SectionHead, FormRow, Choice, KeyValue, Stack, DoneLight, QuietButton, IconButton } from '@kalmex/ui/react'
import { useWorkspace } from './WorkspaceProvider.jsx'
import { Problems, Refusal } from '../ui/pieces.jsx'
import { Fold, ModelFold } from './ModelFold.jsx'
import { createModelsClient, showsLocalBlock } from './modelsClient.js'
import { LocalModelBody, useLocalModel } from './LocalModelBlock.jsx'
import { takeShowResult } from './checkLine.js'
import { useAiState, lineKey, announceAiChange, watchAiChanges } from './aiState.js'
import { formatDate } from '../../lib/format.js'
import { answeringNow, choosable, fallbackLabel, kindName, kindOf, kindWord, labelOf, localRow, providerName, replyModel, rowOf, warningLines, windowKinds } from './modelChoice.js'
import { useFormExit } from './business-profile/useFormExit.jsx'
import { MovedNotes } from './MovedNotes.jsx'
import { KeyDialog, lastFour } from './SettingsWindows.jsx'
import { KeyState } from './KeyState.jsx'

const KEY_OF = { anthropic: 'ANTHROPIC_API_KEY', openai: 'OPENAI_API_KEY', google: 'GOOGLE_API_KEY' }

/** The warnings of a model at a level, each its own line. */
function Warnings({ view, kind, model, level }) {
  const { t } = useTranslation()
  if (!model) return null
  const lines = warningLines(t, view, kind, model, level)
  return lines.length ? <Stack data-warnings={level}>{lines.map((w) => <Note key={w.code}>{w.text}</Note>)}</Stack> : null
}

/** The options of a model Choice: Kalmex's recommendation first (the empty value: back to the level above), then the
 *  models this person may choose, each with its provider as the note. */
function modelOptions(view, kind, level, first) {
  return [{ value: '', label: first, data: 'business' },
    ...choosable(view, kind, level).map((m) => {
      const provider = providerName(view, (rowOf(view, m) || {}).provider)
      return { value: m, label: labelOf(view, m), words: provider, note: <Data of="business">{provider}</Data>, data: 'business' }
    })]
}

/** One kind of work: the defaults this person may write. */
function KindSection({ view, kind, busy, onPick }) {
  const { t } = useTranslation()
  const k = kindOf(view, kind)
  const name = kindName(t, kind)
  const business = k.values.business
  return (
    <div role="region" aria-label={name} data-kind={kind}>
      <SectionHead title={name} note={k.honoured && k.resolved && !k.resolved.model ? t('models.noneReady', { kind: kindWord(t, kind) }) : undefined} />
      <FormRow label={t('models.menu.yourDefault')}>
        <Choice label={t('models.menu.yourDefaultFor', { kind: name })} value={k.values.person || ''} disabled={!!busy}
          searchLabel={t('models.menu.find')} noMatch={t('models.menu.noMatch')} options={modelOptions(view, kind, 'person', fallbackLabel(t, view, kind, 'person'))}
          onChange={(m) => onPick('person', kind, m)} data-wrap-value="" />
      </FormRow>
      <Warnings view={view} kind={kind} model={k.values.person} level="person" />
      {view.manages ? (
        <>
          <FormRow label={t('models.menu.businessDefault')}>
            <Choice label={t('models.menu.businessDefaultFor', { kind: name })} value={business || ''} disabled={!!busy}
              searchLabel={t('models.menu.find')} noMatch={t('models.menu.noMatch')} options={modelOptions(view, kind, 'business', fallbackLabel(t, view, kind, 'business'))}
              onChange={(m) => onPick('business', kind, m)} data-wrap-value="" />
          </FormRow>
          <Warnings view={view} kind={kind} model={business} level="business" />
        </>
      ) : (
        <FormRow label={t('models.menu.businessDefault')}>
          <KeyValue label={t('models.menu.businessDefaultFor', { kind: name })}>{business ? <Data of="business">{labelOf(view, business)}</Data> : fallbackLabel(t, view, kind, 'business')}</KeyValue>
        </FormRow>
      )}
    </div>
  )
}

/** What the window says of a provider's key: the last 4 characters and the day it was saved, with Replace key and Remove key
 *  where this person may change keys (everything the separate AI keys window did). */
function KeyLine({ item, canChange, busy, onReplace, onRemove, onTest }) {
  const { t } = useTranslation()
  if (!item || !item.set) return null
  return (
    <div data-key-line={item.name}>
      <Cluster>
        <Hint>{item.value_hint ? t('ws.ai.key.line', { hint: lastFour(item.value_hint) }) : t('ws.ai.key.lineBare')}
          {item.updated_at ? ` ${t('ws.ai.key.saved', { date: formatDate(item.updated_at) })}` : ''}</Hint>
        {canChange ? <QuietButton disabled={!!busy} data-testid="key-test-again" onClick={onTest}>{t('ws.ai.keyState.testAgain')}</QuietButton> : null}
        {canChange ? <QuietButton disabled={!!busy} onClick={onReplace}>{t('ws.ai.key.replace')}</QuietButton> : null}
        {canChange ? <IconButton icon="trash" label={t('ws.ai.key.remove')} disabled={!!busy} onClick={onRemove} /> : null}
      </Cluster>
    </div>
  )
}

export function ModelsWindow({ onBack, onClose }) {
  const { t } = useTranslation()
  const { workspace, backend, settings: settingsClient } = useWorkspace()
  const client = useMemo(() => createModelsClient({ backend }), [backend])
  const [conns, setConns] = useState(null)             // GET connections: the keys held (last 4 characters, saved on)
  const [keyOf, setKeyOf] = useState(null)             // the provider whose key dialog is open
  const [testing, setTesting] = useState('')           // the provider whose key is being tested by a real call now
  const [setting, setSetting] = useState(null)        // GET /models: the one model setting
  const [view, setView] = useState(null)              // GET /ai/models: each provider's list
  const [problems, setProblems] = useState([])
  const [busy, setBusy] = useState('')
  const [done, setDone] = useState('')               // what really happened last, shown by the done light
  const [showResult] = useState(takeShowResult)
  const [opened, setOpened] = useState(showResult ? 'local' : null)
  const [keyLine, setKeyLine] = useState('')
  const [report, setReport] = useState(null)
  const [doing, setDoing] = useState('')
  const choices = windowKinds(setting)
  const ai = useAiState(backend, workspace?.id, { fresh: true })
  const revision = useRef(0)
  const loadSetting = async () => {
    const request = ++revision.current
    try {
      const next = await client.view()
      if (request === revision.current) setSetting(next)
    } catch (e) {
      if (request === revision.current) setProblems([refusalOf(t, e, 'refusal.fallback.modelsLoad')])
    }
  }
  useEffect(() => watchAiChanges(loadSetting), [client])
  const load = async () => {
    try { setView(await client.models()) } catch (e) { setProblems([refusalOf(t, e, 'refusal.fallback.modelsLoad')]) }
  }
  const loadKeys = () => (settingsClient ? settingsClient.connections().then(setConns).catch(() => {}) : Promise.resolve())
  useEffect(() => { load(); loadSetting(); loadKeys() }, [client])    // eslint-disable-line react-hooks/exhaustive-deps
  const local = useLocalModel(client, { look: true, onSaved: () => { load(); loadSetting() } })

  async function act(key, fn, after) {
    setBusy(key); setProblems([]); setDone('')
    try { await fn(); if (after) await after() } catch (e) {
      setProblems([refusalOf(t, e, 'refusal.fallback.modelSave')])
    } finally { setBusy('') }
  }
  const saved = () => setDone(t('models.saved'))
  const pick = (level, k, model) => act(`pick:${level}:${k}`, () => (model ? client.pick(level, k, model) : client.unpick(level, k)), saved)
  const seen = (id) => act(`seen:${id}`, () => client.closeMoved(id), loadSetting)
  const keyItem = (p) => ((conns && conns.connections) || []).find((i) => i.name === KEY_OF[p])
  const vaultReady = !conns || !conns.vault || conns.vault.configured !== false
  const providerOf = (name) => Object.keys(KEY_OF).find((p) => KEY_OF[p] === name)
  // a saved key is tested by one real, smallest call; the key is green only when that worked. With a key that
  // works the providers' lists of models are read again; by themselves they are read once a day
  const testKey = async (p) => {
    setTesting(p); setReport(null)
    const tested = await client.testKey(p).catch(() => null)       // the state read below says it could not be tested
    setTesting('')
    announceAiChange()
    if (tested?.state !== 'ok') return
    try {
      const next = await client.refresh()
      setView(next)
      const failed = providers.filter(o => (o.held || o.provider === p) && !next.refresh?.[o.provider]?.ok)
      if (failed.length) setReport(refusal(t, 'models.refresh.failed', { names: failed.map(o => o.name).join(', ') }))
      await loadSetting()
      announceAiChange()
    } catch { setReport(refusal(t, 'models.refresh.readFailed')) }
  }
  async function keysChanged() {
    setKeyOf(null); setReport(null); setKeyLine('')
    await loadKeys()
    await load()
    await loadSetting()
    announceAiChange()
  }
  const storeKey = (name, value) => act(`store:${name}`, () => settingsClient.saveConnections({ [name]: value }),
    async () => {
      await keysChanged()
      setOpened(providerOf(name))
      await testKey(providerOf(name))
      await loadSetting()
    })
  const removeKey = (name) => act(`remove:${name}`, () => settingsClient.removeConnection(name),
    keysChanged)
  const providers = (setting?.providers || []).filter(p => KEY_OF[p.provider])
  const held = providers.filter(p => p.held)

  const canChange = !!(view?.can_change && setting?.manages)
  // the only typed text this window keeps is the local model's key: closing with it unsaved asks first
  const exit = useFormExit(local.atSaved && !!local.keyDraft.trim(), local.busy === 'key', () => local.saveKey(local.keyDraft), onClose, onBack)
  if (!workspace) return null
  const now = answeringNow(setting, ai, local)
  const localActive = now?.where === 'local'
  const using = now?.where === 'cloud' ? replyModel(setting) : null
  const initial = localActive ? 'local' : rowOf(setting, replyModel(setting))?.provider || held[0]?.provider || providers[0]?.provider
  const row = opened ?? initial
  const toggle = id => { setOpened(row === id ? '' : id); setKeyLine('') }
  const faultKey = lineKey(ai)
  const localLine = showsLocalBlock(view) ? localRow(local) : null
  // a website can not reach a model on the person's computer: no row for one there
  const ownComputer = local.state ? local.state.self_hosted !== false : !!local.problem
  const localWord = localActive ? t('ws.ai.local.inUse')
    : local.found?.count ? t('models.fold.found', { count: local.found.count })
      : localLine ? t(`ws.ai.row.${localLine.word}`) : ''
  return (
    <div data-testid="models-window">
      <Window id="ai-models" title={t('ws.biz.models')} onBack={exit.back} onClose={exit.close}>
        {exit.prompt}
        <Problems items={problems} />
        {done ? <DoneLight>{done}</DoneLight> : null}
        {conns && !vaultReady ? <Note>{t('ws.settings.noVault')}</Note> : null}
        {setting === null && !problems.length ? <Note>{t('ws.ai.loading')}</Note> : null}
        {setting ? (
          <div role="region" aria-label={t('ws.ai.list')} data-ai-list="" data-testid="ai-keys">
            {providers.map(provider => {
              const { provider: p, held: hasKey } = provider
              const item = keyItem(p)
              const edit = canChange && conns?.can_change !== false && vaultReady && ai?.can_add_key !== false && item
              const keyOpen = keyLine === p
              return (
                <ModelFold key={p} provider={provider} setting={setting} live={view?.models} ai={ai} testing={testing === p}
                  using={using} open={row === p} toggle={() => toggle(p)} busy={!!busy}
                  onUse={m => pick('person', 'conversation', m)}
                  action={edit ? <Button compact disabled={!!busy} variant={!hasKey && row === p ? 'main' : 'secondary'}
                    aria-expanded={hasKey ? keyOpen : undefined} onClick={() => {
                      if (!hasKey) return setKeyOf(p)
                      setOpened(p); setKeyLine(keyOpen ? '' : p)
                    }}>{hasKey ? t('models.fold.key') : t('ws.ai.row.addKey')}</Button> : null}>
                  {keyOpen && edit ? <div data-fold-body="">
                    <KeyState provider={p} held={hasKey} testing={testing === p} server={ai?.keys?.[p]} />
                    <KeyLine item={item} canChange={canChange} busy={busy || testing}
                      onReplace={() => setKeyOf(p)} onRemove={() => setKeyOf(p)} onTest={() => testKey(p)} />
                    <Refusal value={report} look="inline" data-refresh-result="" />
                  </div> : null}
                </ModelFold>
              )
            })}
            {ownComputer ? <Fold id="local" name={t('ws.ai.local.rowName')} word={localLine?.word} open={row === 'local'} toggle={() => toggle('local')}
              state={<span>{localWord}</span>}>
              <div data-fold-body="">
                {localLine ? <LocalModelBody L={local} openMore={showResult} />
                  : local.problem ? <Problems items={[local.problem]} /> : <Hint>{t(local.state ? 'models.fold.manager' : 'ws.ai.loading')}</Hint>}
              </div>
            </Fold> : null}
            {choices.length ? <Fold id="kinds" name={t('ws.ai.do.title')} open={row === 'kinds'} toggle={() => toggle('kinds')}>
              <div data-fold-body="" data-ai-do="">
                <Table cols="minmax(0, 1fr) minmax(0, 1.4fr) auto" label={t('ws.ai.do.title')} stack={false}>
                  {choices.map((k) => {
                    const m = (kindOf(setting, k.kind) || {}).resolved
                    return (
                      <Fragment key={k.kind}>
                        <TableRow data-do-kind={k.kind}>
                          <span data-wrap="true">{kindName(t, k.kind)}</span>
                          {m && m.model ? <Data of="business" data-wrap>{labelOf(setting, m.model)}</Data> : <span data-wrap="true">{t('ws.ai.do.none')}</span>}
                          <Button variant="ghost" compact aria-expanded={doing === k.kind} onClick={() => setDoing(doing === k.kind ? '' : k.kind)}
                            aria-label={t('ws.ai.do.changeFor', { kind: kindName(t, k.kind) })}>{t('ws.ai.do.change')}</Button>
                        </TableRow>
                        {doing === k.kind ? <TableRow data-kind-options="">
                          <KindSection data-wrap view={setting} kind={doing} busy={busy} onPick={pick} />
                        </TableRow> : null}
                      </Fragment>
                    )
                  })}
                </Table>
              </div>
            </Fold> : null}
          </div>
        ) : null}
        {faultKey && !(ai.state === 'no_key' && ai.can_add_key) ? <div role="status" data-ai-fault={ai.state}><Note>{t(faultKey)}</Note></div> : null}
        {setting ? <MovedNotes view={setting} busy={!!busy} onSeen={seen} /> : null}
        {canChange && keyOf && keyItem(keyOf) ? <KeyDialog item={keyItem(keyOf)} busy={busy} onStore={storeKey} onRemove={removeKey} onClose={() => setKeyOf(null)} /> : null}
      </Window>
    </div>
  )
}
