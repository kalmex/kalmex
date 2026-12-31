// The board of the command deck: the five numbers, the day as a line, and what Lite adds as quiet outlines.
import { useCallback, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button, Data, DocumentLink, Icon, Label, Skeleton } from '@kalmex/ui/react'
import { formatTime } from '../../lib/format.js'
import { cellOf } from './cells.js'
import { comingRows, dayEntries, dayHours, lanes } from './dayLine.js'

const LONG = 7           // a figure of more signs than this is drawn one step smaller
const LONG_NAME = 24     // a title of more letters than this may not fit beside its hour

function Cell({ cell, open, onPress }) {
  const { t } = useTranslation()
  const figure = cell.figure === undefined ? '' : String(cell.figure)
  const long = cell.time && cell.name.length > LONG_NAME
  const body = <>
    <span data-cell-label=""><Icon name={cell.icon} />{cell.label}</span>
    {cell.wait ? <span data-cell-figure="" data-wait=""><Skeleton width={44} height={44} label={t('deck.reading')} /></span>
      : cell.word ? <span data-cell-figure="" data-word="">{cell.word}</span>
        : cell.off ? <span data-cell-figure="" data-off="" />
          : <span data-cell-figure="" data-long={figure.length > LONG || undefined}><Data of="business">{figure}</Data></span>}
    <span data-cell-line="">
      {cell.wait ? <Skeleton data-wait-line="" /> : <>
        {cell.lead && <b>{cell.lead}</b>}
        {cell.line && <span>{cell.line}</span>}
        {/* a title too long for the line stands after its hour, so the hour is never the part that is cut */}
        {long && <Data of="business">{cell.time}</Data>}
        {cell.name && <Data of="business" data-name="" title={cell.name}>{cell.name}</Data>}
        {cell.time && !long && <span data-time="">, <Data of="business">{cell.time}</Data></span>}
      </>}
    </span>
    <span data-cell-press="">{cell.press && <>{cell.press}<Icon name={cell.arrow} /></>}</span>
  </>
  const about = { 'data-number': cell.key, 'data-calm': cell.calm || undefined, 'data-tone': cell.tone || undefined }
  if (!cell.press) return (<div {...about} aria-busy={cell.wait || undefined}><span className="k-in">{body}</span></div>)
  return <Button flat {...about} aria-expanded={open === undefined ? undefined : String(open)} aria-controls={open ? 'deck-list' : undefined}
    onClick={() => onPress(cell)}>{body}</Button>
}

export function Numbers({ numbers, day, open, onPress }) {
  const { t, i18n } = useTranslation()
  const lists = { mails: 'mails', calendar: 'day' }
  const walk = event => {
    const by = { ArrowRight: 1, ArrowLeft: -1 }[event.key] * (i18n.dir() === 'rtl' ? -1 : 1)
    if (!by) return
    const cells = [...event.currentTarget.querySelectorAll('button[data-number]')]
    const next = cells[cells.indexOf(event.target) + by]
    if (next) { event.preventDefault(); next.focus() }
  }
  return <section data-numbers="" aria-label={t('deck.numbers')} onKeyDown={walk}>
    {numbers.filter(n => n.state !== 'not_yours').map(n => <Cell key={n.key} cell={cellOf(n, t, day)} onPress={onPress}
      open={n.state === 'ok' && lists[n.key] ? open === lists[n.key] : undefined} />)}
  </section>
}

/** One entry of the day; a press opens it where it lives: the calendar's own page, or the task. */
export function Entry({ entry, onTask, onDay, children, ...rest }) {
  const about = { ...rest, 'data-entry': entry.id, 'data-kind': entry.kind, 'data-past': entry.past || undefined, 'data-done': entry.done || undefined }
  if (entry.kind === 'event' && entry.link) return (<DocumentLink className="k-plain" href={entry.link} {...about}>{children}</DocumentLink>)
  if (entry.kind === 'event' && !onDay) return (<span {...about}>{children}</span>)
  return <Button flat {...about} onClick={() => (entry.kind === 'task' ? onTask(entry.id) : onDay())}>{children}</Button>
}

function useLanes(track, entries, hours) {
  const [found, setFound] = useState([])
  const place = useCallback(() => {
    const width = track.current?.clientWidth
    if (!width) return
    const rtl = getComputedStyle(track.current).direction === 'rtl'
    const next = lanes([...track.current.querySelectorAll('[data-entry-place]')].map(el => {
      const start = rtl ? width - el.offsetLeft - el.offsetWidth : el.offsetLeft
      return { start, end: start + el.offsetWidth }
    }))
    setFound(old => (old.join() === next.join() ? old : next))
  }, [track])
  useLayoutEffect(() => {
    place()
    const observer = new ResizeObserver(place)
    observer.observe(track.current)
    for (const el of track.current.querySelectorAll('[data-entry-place]')) observer.observe(el)
    return () => observer.disconnect()
  }, [place, track, entries, hours])
  return found
}

const percent = part => `${Math.round(part * 100000) / 1000}%`

export function DayLine({ day, wait, unread, now, narrow, onTask, onDay }) {
  const { t } = useTranslation()
  const track = useRef(null)
  const { timed, whole, minute } = useMemo(() => dayEntries(day, now), [day, now])
  const hours = useMemo(() => dayHours(timed, minute), [timed, minute])
  const rows = comingRows(timed)
  if (narrow) {
    const rest = day.length - rows.length
    return (<section data-deck-day="" aria-label={t('deck.today')}>
      <div data-day-head=""><Label>{t('deck.today')}</Label>
        {rest > 0 && <Button variant="link" onClick={onDay}>+{rest}</Button>}</div>
      <div data-day-rows="">
        {wait ? [0, 1, 2].map(i => <span key={i} data-day-wait=""><Skeleton data-wait-line="" /></span>)
          : rows.length ? rows.map(entry => <DayRow key={entry.kind + entry.id} entry={entry} onTask={onTask} onDay={onDay} />)
            : <span data-day-none="">{whole.length ? <Data of="business">{whole[0].title}</Data> : t(unread ? 'deck.notRead' : 'deck.calendar.none')}</span>}
      </div>
    </section>)
  }
  return <section data-deck-day="" aria-label={t('deck.today')}>
    <div data-day-head=""><Label>{t('deck.today')}</Label></div>
    <Track {...{ track, timed, whole, hours, minute, now, onTask, onDay }} />
  </section>
}

function Track({ track, timed, whole, hours, minute, now, onTask, onDay }) {
  const { t } = useTranslation()
  const found = useLanes(track, timed, hours)
  const hidden = whole.length + timed.filter((_, i) => found[i] === null).length
  return <div data-track="" data-lanes={found.includes(1) ? 2 : 1} ref={track}>
    {hours.marks.map(hour => <span key={hour} data-hour-mark="" style={{ insetInlineStart: percent(hours.place(hour * 60)) } /* k-guard: allow, the hour is a place, not a style */}>
      <Data of="business">{String(hour).padStart(2, '0') + ':00'}</Data></span>)}
    <span data-day-now="" style={{ insetInlineStart: percent(hours.place(minute)) } /* k-guard: allow, the time of now is a place, not a style */}>
      <Data of="business">{formatTime(now)}</Data></span>
    {timed.map((entry, i) => {
      const start = hours.place(entry.start)
      // an entry late in the evening stands at the end of the line, so its words stay on it
      const late = entry.start / 60 + 2 > hours.to
      return <span key={entry.kind + entry.id} data-entry-place="" data-late-hour={late || undefined} data-lane={found[i] ?? 'none'}
        style={{ '--at': percent(start), '--long': percent(entry.end ? hours.place(entry.end) - start : 0) } /* k-guard: allow, its hours are a place and a length, not a style */}>
        <Entry entry={entry} onTask={onTask} onDay={onDay} data-line-data="business" title={entry.title} aria-label={[formatTime(entry.at), entry.title].join(' ')}>{entry.kind === 'task' && <i data-ring="" aria-hidden="true" />}<Data of="business">{entry.title}</Data></Entry>
      </span>
    })}
    {hidden > 0 && <Button variant="link" data-day-more="" aria-label={t('deck.moreToday', { count: hidden })} onClick={onDay}>+{hidden}</Button>}
  </div>
}

const spell = (t, minutes) => (minutes < 60 ? t('deck.minutes', { count: minutes }) : t('deck.hours', { count: Math.round(minutes / 6) / 10 }))

export function DayRow({ entry, onTask, onDay }) {
  const { t } = useTranslation()
  return <Entry entry={entry} onTask={onTask} onDay={onDay} data-day-row="">
    <Data of="business" data-row-time="">{entry.at ? formatTime(entry.at) : t('deck.allDay')}</Data>
    <Data of="business" data-row-name="">{entry.title}</Data>
    <span data-row-note="">{entry.done ? t('deck.done') : entry.kind === 'task' ? t('deck.task') : entry.end > entry.start ? spell(t, entry.end - entry.start) : ''}</span>
  </Entry>
}

const LITE = 'https://kalmex.ai'
const PARTS = [['money', 'money', 12], ['social', 'trend', 0], ['quotes', 'bill', 4]]

/** What Lite adds: a name and an outline each, no number and no light. */
export function Lite() {
  const { t } = useTranslation()
  return <section data-lite="" aria-label={t('deck.lite')}>
    {PARTS.map(([key, icon, shapes]) => <div key={key} data-lite-part={key}>
      <div data-lite-head=""><Icon name={icon} /><span>{t(`deck.lite.${key}`)}</span><small>{t('deck.lite')}</small></div>
      <div data-lite-shape="" aria-hidden="true">
        {shapes ? Array.from({ length: shapes }, (_, i) => <i key={i} />)
          : <svg viewBox="0 0 100 100" preserveAspectRatio="none"><path d="M0 74C8 71 14 76 22 71S34 52 44 48S54 34 62 32S76 30 82 17S94 6 100 0" /><path d="M0 92C14 89 24 86 36 83S58 74 72 76S90 67 100 64" /></svg>}
      </div>
    </div>)}
    <DocumentLink className="k-plain" data-lite-link="" href={LITE}>{t('deck.seeLite')}</DocumentLink>
  </section>
}
