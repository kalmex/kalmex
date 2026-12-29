// A document saved as PDF is text and links, not only a picture of them: made in a real browser by shareFiles.js, then
// read back from the file's own bytes the way a PDF reader does (the font's table of letters, the pieces of text, the
// link areas). Saved as JPG it is the same A4 pages, each a picture (owner, 26 Dec 2026: "jpg report, fit to A4 size").
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { PDFArray, PDFDict, PDFDocument, PDFName, PDFRawStream, decodePDFRawStream } from 'pdf-lib'
import { browserSession } from './exchangeBrowser.mjs'
import { CASES } from './exchangeCaseFakes.mjs'
import { limit } from '../../testLimit.mjs'

const HEBREW = '\u05E9\u05B8\u05DC\u05D5\u05DD \u05DC\u05DB\u05DD'                    // two words, the first with a vowel mark
const ARABIC = '\u0627\u0644\u0633\u0644\u0627\u0645'
const LINKS = ['https://shop.example.org/list?id=5&x=(a)', 'https://www.example.com/a_b/c#page=2', 'https://example.net/bold']
const TEXT = [
  '## Prices', '', `The cheapest is [5,289](${LINKS[0]}), see ([example.com](${LINKS[1]})). C# and a_b, 5 * 3 > 14.`, '',
  'Caf\u00E9, \u0141\u00F3d\u017A, \u20AA 49, \u20AC 20, \u4F60\u597D, \u{1F469}\u200D\u{1F4BB}.', '',
  '1. First', '2. Second', '',
  '| No | Shop | Price |', '|---|---|---|',
  ...Array.from({ length: 70 }, (_, i) => `| ${i + 1} | Shop ${i + 1} | ${i} \u20AA |`), '',
  HEBREW, '', ARABIC, '', `**[Last](${LINKS[2]})**`,
].join('\n')

/** What a reader finds in the file: every page's lines of text and its links with their areas. */
async function readPdf(bytes) {
  const pdf = await PDFDocument.load(bytes)
  const say = (stream) => Buffer.from(decodePDFRawStream(stream).decode()).toString('latin1')
  return pdf.getPages().map(({ node }) => {
    const { context } = pdf
    const fonts = node.Resources().lookup(PDFName.of('Font'), PDFDict)
    const contents = node.Contents() instanceof PDFArray ? node.Contents().asArray().map((ref) => context.lookup(ref)) : [node.Contents()]
    const lines = []
    let letters = null
    for (const [, font, hex] of contents.map(say).join('\n').matchAll(/\/(\S+) [\d.]+ Tf|<([0-9A-Fa-f]+)> Tj/g)) {
      if (font) {
        const map = say(fonts.lookup(PDFName.of(font), PDFDict).lookup(PDFName.of('ToUnicode'), PDFRawStream))
        letters = new Map(Array.from(map.matchAll(/<([0-9a-f]{4})> <([0-9a-f]+)>/g), ([, id, text]) =>
          [id, String.fromCharCode(...text.match(/.{4}/g).map((c) => parseInt(c, 16)))]))
      } else {
        const ids = hex.toLowerCase().match(/.{4}/g)
        assert.ok(ids.length > 1, 'Chrome drops a piece of one letter')
        lines.push(ids.map((id) => letters.get(id)).join('').trim())
      }
    }
    const links = (node.Annots()?.asArray() || []).map((ref) => {
      const link = context.lookup(ref, PDFDict)
      const { x, y, width, height } = link.lookup(PDFName.of('Rect'), PDFArray).asRectangle()
      assert.ok(x > 0 && y > 0 && x + width < 595 && y + height < 842 && width > 20 && height > 8, 'the area lies on the page')
      return link.lookup(PDFName.of('A'), PDFDict).lookup(PDFName.of('URI')).asString()
        .replace(/[0-9A-F]{2}/gi, (h) => String.fromCharCode(parseInt(h, 16)))
    })
    return { lines, links }
  })
}

test('a document saved as PDF holds its words in reading order and its links with their full address', { timeout: limit(180000) }, async ({ signal }) => {
  const problems = []
  for await (const { page } of browserSession({ width: 1366, height: 768 }, problems, { signal })) {
    const file = (kind) => page.evaluate(async ([doc, kind]) => {
      const { documentFiles } = await import('/src/hud/chat2/shareFiles.js')
      const [blob] = await documentFiles(doc, kind)
      return { type: blob.type, bytes: Array.from(new Uint8Array(await blob.arrayBuffer())) }
    }, [{ title: 'Price list', text: TEXT }, kind])
    const pdf = await file('pdf')
    assert.equal(pdf.type, 'application/pdf')
    const pages = await readPdf(Uint8Array.from(pdf.bytes))
    assert.ok(pages.length > 1, 'a long table needs more than one page')
    assert.ok(pages.every((p) => p.lines.length), 'every page has text')
    const turned = (word) => Array.from(new Intl.Segmenter('he', { granularity: 'grapheme' }).segment(word), (s) => [...s.segment].reverse().join('')).reverse().join('')
    assert.ok(pages.slice(1, -1).every((p) => p.lines.slice(0, 3).join() === 'No,Shop,Price'), 'the table has its head again on each page')
    const lines = pages.flatMap((p, i) => (i && p.lines[0] === 'No' ? p.lines.slice(3) : p.lines))
    assert.deepEqual(lines, [
      'Price list', 'Prices', 'The cheapest is 5,289 (shop.example.org), see (example.com). C# and a_b, 5 * 3 > 14.',
      'Caf\u00E9, \u0141\u00F3d\u017A, \u20AA 49, \u20AC 20, \u4F60\u597D, \u{1F469}\u200D\u{1F4BB}.', '1.', 'First', '2.', 'Second',
      'No', 'Shop', 'Price', ...Array.from({ length: 70 }, (_, i) => [`${i + 1}`, `Shop ${i + 1}`, `${i} \u20AA`]).flat(),
      turned(HEBREW), turned(ARABIC), 'Last (example.net)'], 'Hebrew and Arabic stand as painted, last letter first; a reader turns them')
    assert.deepEqual(pages.flatMap((p) => p.links), LINKS)
    // a link is seen: its letters, and nothing else of a page without a heading, are painted in the paper's accent colour
    const accent = (text, kind) => page.evaluate(async ([text, kind]) => {
      const { documentFiles } = await import('/src/hud/chat2/shareFiles.js')
      let [blob] = await documentFiles({ title: '', text }, kind)
      if (kind === 'pdf') {
        const bytes = new Uint8Array(await blob.arrayBuffer()), at = bytes.findIndex((b, i) => b === 0xff && bytes[i + 1] === 0xd8 && bytes[i + 2] === 0xff)
        blob = new Blob([bytes.slice(at)], { type: 'image/jpeg' })
      }
      const picture = await createImageBitmap(blob)
      const ctx = Object.assign(document.createElement('canvas'), { width: picture.width, height: picture.height }).getContext('2d')
      ctx.drawImage(picture, 0, 0)
      const { data } = ctx.getImageData(0, 0, picture.width, picture.height)
      const places = []
      for (let i = 0; i < data.length; i += 4) if (data[i] < 90 && data[i + 1] > 90 && data[i + 1] < 170 && data[i + 2] > 130) places.push((i / 4) % picture.width)
      return { dots: places.length, from: Math.min(...places), to: Math.max(...places) }
    }, [text, kind])
    for (const kind of ['pdf', 'jpg']) {
      assert.equal((await accent('See the page at example.com now.', kind)).dots, 0)
      const link = await accent(`See the page at ${LINKS[1]} now.`, kind)
      assert.ok(link.dots > 200 && link.from > 250 && link.to < 550, JSON.stringify(link))
      const turnedLink = await accent(`${HEBREW} (${LINKS[1]}).`, kind)
      assert.ok(turnedLink.dots > 200 && turnedLink.from > 800 && turnedLink.to < 1040, JSON.stringify(turnedLink))
    }
  }
  assert.deepEqual(problems, [])
})

test('a document saved as JPG is one A4 picture for each page of the PDF; several pages are one download on a computer and one share sheet on a phone', { timeout: limit(180000) }, async ({ signal }) => {
  const problems = []
  const shown = { ...CASES.document, setup: structuredClone(CASES.document.setup) }
  for await (const { page, show } of browserSession({ width: 1366, height: 768 }, problems, { signal })) {
    const made = await page.evaluate(async (doc) => {
      const { documentFiles } = await import('/src/hud/chat2/shareFiles.js')
      const pictures = await documentFiles(doc, 'jpg')
      const pdf = new TextDecoder('latin1').decode(await (await documentFiles(doc, 'pdf'))[0].arrayBuffer())
      return { pages: pdf.match(/\/Subtype \/Image/g).length, pictures: await Promise.all(pictures.map(async (f) => {
        const { width, height } = await createImageBitmap(f)
        return { name: f.name, type: f.type, width, height, inPdf: pdf.includes(new TextDecoder('latin1').decode(await f.arrayBuffer())) }
      })) }
    }, { title: 'Price list: shops', text: TEXT })
    assert.ok(made.pages > 1)
    assert.deepEqual(made.pictures, Array.from({ length: made.pages }, (_, i) => (
      { name: `Price list shops ${i + 1}.jpg`, type: 'image/jpeg', width: 1240, height: 1754, inPdf: true })))
    // a press of Share in the chat: what the browser saves
    const press = async (answer) => {
      Object.assign(shown.setup.results.r1, { title: 'Price list', answer })
      await show(shown, {})
      const downloads = []
      const heard = (d) => downloads.push(d)
      page.on('download', heard)
      await page.getByTestId('chat2-document-share').click()
      await page.getByTestId('chat2-share-jpg').click()
      await page.getByTestId('chat2-share-menu').waitFor({ state: 'detached' })
      await page.waitForTimeout(600)
      page.off('download', heard)
      return Promise.all(downloads.map(async (d) => [d.suggestedFilename(), readFileSync(await d.path())]))
    }
    const [[short, picture], ...more] = await press('One page.')
    assert.deepEqual([short, more.length], ['Price list.jpg', 0])
    assert.equal(picture.readUInt16BE(0), 0xffd8)
    const [[long, zip], ...others] = await press(TEXT)
    assert.deepEqual([long, others.length], ['Price list.zip', 0], 'a second download of one press is what Chrome asks about')
    for (let i = 1; i <= made.pages; i += 1) assert.ok(zip.includes(`Price list ${i}.jpg`), `page ${i} is in it`)
    // a phone: its share sheet gets every page; a closed sheet is no fault and no download, a sheet that can not open is a download
    const sheet = (answer) => page.evaluate(async ([doc, answer]) => {
      const { documentFiles, saveFiles } = await import('/src/hud/chat2/shareFiles.js')
      const real = window.matchMedia
      const got = { shared: [], saved: [] }
      window.matchMedia = (q) => (q === '(pointer: coarse)' ? { matches: true } : real.call(window, q))
      navigator.canShare = () => true
      navigator.share = async ({ files }) => { got.shared = files.map((f) => f.name); if (answer) throw new DOMException('', answer) }
      const press = HTMLAnchorElement.prototype.click
      HTMLAnchorElement.prototype.click = function () { got.saved.push(this.download) }
      try { for (const kind of ['jpg', 'pdf']) await saveFiles(await documentFiles(doc, kind), doc.title) }
      finally { window.matchMedia = real; HTMLAnchorElement.prototype.click = press; delete navigator.canShare; delete navigator.share }
      return got
    }, [{ title: 'Price list', text: TEXT }, answer])
    const names = made.pictures.map((_, i) => `Price list ${i + 1}.jpg`)
    assert.deepEqual(await sheet(''), { shared: names, saved: ['Price list.pdf'] })
    assert.deepEqual(await sheet('AbortError'), { shared: names, saved: ['Price list.pdf'] })
    assert.deepEqual(await sheet('NotAllowedError'), { shared: names, saved: ['Price list.zip', 'Price list.pdf'] })
  }
  assert.deepEqual(problems, [])
})
