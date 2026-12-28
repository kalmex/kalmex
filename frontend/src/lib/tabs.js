// Something the person did in one tab that the server writes no note of: this tab and every other tab of the browser hear
// it by its name and read again what depends on it. Only the name travels, never what was done.
//
//   tellTabs('kalmex-result-read')          every tab, this one included
//   tellOtherTabs('kalmex-picture-changed') the others only: this one shows it already
//   onAnyTab('kalmex-result-read', read)    -> stop listening

const key = name => `kalmex.told.${name}`

export function tellOtherTabs(name) {
  try { localStorage.setItem(key(name), String(Date.now())) } catch { /* no storage: the other tabs hear it when they open again */ }
}

export function tellTabs(name) {
  tellOtherTabs(name)
  if (typeof window !== 'undefined') window.dispatchEvent(new Event(name))
}

export function onAnyTab(name, fn) {
  if (typeof window === 'undefined') return () => {}
  const here = () => fn()
  const there = event => { if (event.key === key(name)) fn() }
  window.addEventListener(name, here)
  window.addEventListener('storage', there)
  return () => {
    window.removeEventListener(name, here)
    window.removeEventListener('storage', there)
  }
}
