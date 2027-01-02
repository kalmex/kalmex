// The page's own files that are loaded when they are needed: every one of them comes through here.
//   const History = later(() => import('./screens/History.jsx'))         a screen
//   const { zipFile } = await pageFile(() => import('./documentZip.js'))  a part of the program
// A file that does not come is asked for again a few times. Is a newer version of the page in place, the files of this one are gone for
// good: then the page is loaded anew, once (hud/WebUpdate.jsx). Otherwise the error goes on to whoever asked.
import { lazy } from 'react'
import { latestWeb, webBuild } from './appVersion.js'

const PAUSES = [500, 1500, 4000]
let page = null

/** hud/WebUpdate.jsx stands here, which knows what the person is writing: { renew(latest) -> true when the page is being left, carry() }. */
export function holdsPage(holder) {
  page = holder
  return () => { if (page === holder) page = null }
}
/** What is being written in the chat goes along when the page is loaded anew by a button. */
export const carryWriting = () => page?.carry()

/** One that did not come has an empty sheet, or one that can not be read. */
const stands = (link) => { try { return link.sheet.cssRules.length > 0 } catch { return false } }
/** A style file that did not come is asked for again: the loader counts it as loaded after its first try, and the screen would stand without it. */
async function styles() {
  const links = [...globalThis.document?.querySelectorAll('link[rel="stylesheet"]') || []].filter((link) => link.href.startsWith(location.origin))
  const here = new Set(links.filter(stands).map((link) => link.href))
  await Promise.all([...new Set(links.map((link) => link.href))].filter((href) => !here.has(href)).map((href) => new Promise((come, fail) => {
    const link = Object.assign(document.createElement('link'), { rel: 'stylesheet', href, onload: come, onerror: () => fail(new Error('no style file ' + href)) })
    document.head.append(link)
  })))
}

export async function pageFile(load, { build = webBuild, pauses = PAUSES } = {}) {
  for (let attempt = 0; ; attempt++) {
    try {
      const file = await load()
      await styles()
      return file
    } catch (error) {
      const latest = build ? await latestWeb(AbortSignal.timeout(4000)) : null
      const gone = latest && latest.id !== build
      if (gone && page?.renew(latest)) return new Promise(() => {})
      if (gone || attempt === pauses.length) throw error
      await new Promise((done) => setTimeout(done, pauses[attempt]))
    }
  }
}

export const later = (load) => lazy(() => pageFile(load))
