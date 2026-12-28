// What a reply looked up, in the person's words (S18 - REGISTRY-SLICE-1, the slip record `lookup.done`): the
// department and the item it read, and the detail its slip asked, every word from the locale file
// (hud.chat2.look.*), e.g. "Looked up: Costs > charges, your last reply". Pure: `t` is i18next's.

/** One lookup as the person reads it. */
export function lookedUpLine(t, look) {
  if (look.item?.startsWith('source.')) {
    if (look.item === 'source.maps_lookup' && look.op === 'reading') return t('hud.chat2.maps.reading')
    const source = t(`hud.chat2.source.${look.item.slice('source.'.length)}`, { defaultValue: look.asked?.label || t('hud.chat2.source.other') })
    return t(look.op === 'reading' ? 'hud.chat2.readingSource'
      : look.recorded ? 'hud.chat2.readSource' : 'hud.chat2.failedSource', { source })
  }
  if (look.item === 'chat.reply') return t('hud.chat2.look.waitedReply')     // S18 - FOLLOW-UP-WAITS
  const [dept, item] = String(look.item || '').split('.')
  const path = t('hud.chat2.look.path', { department: t(`hud.chat2.look.dept.${dept}`, { defaultValue: dept }),
    item: t(`hud.chat2.look.item.${look.item}`, { defaultValue: item || '' }) })
  const asked = look.asked || {}
  const of = asked.of
  // a department may say its own `of` (work: "item 3", "the newest one"), else the reply's words
  const ofWords = (k, o = {}) => t(`hud.chat2.look.of.${dept}.${k}`, { ...o, defaultValue: t(`hud.chat2.look.of.${k}`, o) })
  const detail = of === 'last' || of === 'previous' ? ofWords(of)
    : of ? ofWords('number', { n: of })
      : asked.period ? t(`hud.chat2.look.period.${asked.period}`, { defaultValue: asked.period }) : ''
  return t('hud.chat2.lookedUp', { what: detail ? t('hud.chat2.look.withDetail', { path, detail }) : path })
}
