// Share as PDF or JPG: the document a card opens (a saved result's text) or an answer's
// words, laid out once by the kit (packages/kalmex-ui/src/js/documentPages.js on the kit's one markdown parser) in A4
// pages and painted on a canvas. A JPG is one page, so a long document is several pictures; the PDF is the same pages
// with their words and links over them (documentPdf.js, loaded only when a PDF is made). Made in the browser: nothing is
// sent anywhere. The paper's colours and the fonts are kit settings (--k-print-*, --k-font-*).
import { documentFaces, layoutDocument, paintPage } from '../../lib/kit.js'
import { placeLetters } from './documentLetters.js'
import { pageFile } from '../../lib/pageFile.js'

function settings() {
  const css = getComputedStyle(document.documentElement)
  const v = (name) => css.getPropertyValue(name).trim()
  return {
    colors: { paper: v('--k-print-paper'), ink: v('--k-print-ink'), muted: v('--k-print-muted'), accent: v('--k-print-accent'),
      rule: v('--k-print-rule'), code: v('--k-print-code'), deep: v('--k-print-deep'), gold: v('--k-print-gold'), tint: v('--k-print-tint') },
    fonts: { sans: v('--k-font-sans') || 'sans-serif', mono: v('--k-font-mono') || 'monospace' },
  }
}

const blobOf = (canvas, type, quality) => new Promise((resolve, reject) =>
  canvas.toBlob((b) => (b ? resolve(b) : reject(new Error('canvas'))), type, quality))

/** The files of a document: kind 'pdf' (one file) or 'jpg' (one for each page); doc { title, text, meta, frame, name: the file's name where it is not the title }. -> [File]. */
export async function documentFiles(doc, kind) {
  const { colors, fonts } = settings()
  const canvas = document.createElement('canvas')
  const ctx = canvas.getContext('2d')
  const measure = (text, font) => { ctx.font = font; return ctx.measureText(text).width }
  // The letters' fonts first: a canvas never waits for one, and a line measured in another font runs off the paper.
  const letters = [doc.title, doc.meta, doc.text, doc.frame?.business, doc.frame?.when, doc.frame?.madeBy].join(' ')
  await Promise.all(documentFaces(fonts).map((face) => document.fonts.load(face, letters).catch(() => {})))
  const laid = layoutDocument(doc, { measure, fonts })
  placeLetters(laid.pages, measure)
  const pictures = []
  for (const page of laid.pages) {
    canvas.width = laid.width
    canvas.height = page.height
    paintPage(ctx, page, laid.width, colors)
    pictures.push(await blobOf(canvas, 'image/jpeg', 0.92))
  }
  if (kind === 'jpg') {
    return pictures.map((picture, i) => new File([picture], fileName(doc.name || doc.title, kind, pictures.length > 1 ? i + 1 : 0), { type: 'image/jpeg' }))
  }
  const { documentPdf } = await pageFile(() => import('./documentPdf.js'))
  const bytes = await documentPdf({ title: doc.title, laid, pictures: await Promise.all(pictures.map((p) => p.arrayBuffer())) })
  return [new File([bytes], fileName(doc.name || doc.title, kind), { type: 'application/pdf' })]
}

/** A file name from a title: its letters, digits, spaces, dots and hyphens, at most 80 characters, then the page's number
 *  when the document is several files. */
export function fileName(title, kind, page = 0) {
  const base = String(title || '').replace(/[^\p{L}\p{N} ._-]/gu, '').replace(/\s+/g, ' ').trim().slice(0, 80).trim() || 'document'
  return `${base}${page ? ` ${page}` : ''}.${kind}`
}

/** Hand the files of one press to the person. Pictures on a phone or a tablet go to its share sheet, all of them at once
 *  (Photos and the chats are there). Everywhere else it is always ONE download, several pages in one ZIP: at the second
 *  download of a press Chrome asks whether the site may save several files, and after Block, or after closing that
 *  question, it saves nothing of this site any more, the PDF neither, without a word. */
export async function saveFiles(files, title) {
  const pictures = files.every((f) => f.type.startsWith('image/'))
  if (pictures && window.matchMedia('(pointer: coarse)').matches && navigator.canShare?.({ files })) {
    try { return await navigator.share({ files }) } catch (e) { if (e?.name === 'AbortError') return }     // the person closed the sheet
  }
  const file = files.length > 1 ? await (await pageFile(() => import('./documentZip.js'))).zipFile(files, fileName(title, 'zip')) : files[0]
  const a = document.createElement('a')
  a.href = URL.createObjectURL(file)
  a.download = file.name
  document.body.appendChild(a)
  a.click()
  a.remove()
  setTimeout(() => URL.revokeObjectURL(a.href), 2000)
}

/** The address a shared document opens at: its History result view. The server lets only signed-in members of its
 *  business read it (GET /history/results/{rid}: the sign-in, the business, the result's own business and its
 *  sharing). */
export function resultLink(resultId, origin = globalThis.location.origin) {
  return `${origin}/history?${new URLSearchParams({ tab: 'results', result: String(resultId) })}`
}
