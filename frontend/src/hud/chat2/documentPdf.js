// A laid-out document as a PDF: each page is the painted picture (shareFiles.js), so every script the browser can draw
// looks right without a font in the file, and over it stand the page's words, not painted (text mode 3, as a scanned page
// with its text), so a reader selects, searches and copies them, and its links as places to press. The words are the
// document's own letters, placed where the browser puts them. Loaded only when a PDF is made; pdf-lib writes the file.
import { PDFDocument, PDFHexString, PDFName, PDFString, TextRenderingMode, beginText, endText, setCharacterSqueeze, setFontAndSize,
  setTextMatrix, setTextRenderingMode, showText } from 'pdf-lib'

const A4 = [595.28, 841.89]                 // an A4 page in PDF points
const FACE = 'KalmexText'
const EM = 1000                             // the units of one em, in the font and in the PDF's widths
const UP = 950, DOWN = -250                 // how far a line's marked area goes above and below its baseline
const round = (n) => Math.round(n * 100) / 100

/** A TrueType font of two empty letters, written here: the words over the picture need a font, and paint nothing.
 *  The six tables a PDF asks of an embedded TrueType font, each value a 16-bit number. */
function emptyFont() {
  const u16 = (...values) => Uint8Array.from(values.flatMap((v) => [(v >> 8) & 255, v & 255]))
  const tables = {
    glyf: u16(0, 0),
    head: u16(1, 0, 1, 0, 0, 0, 0x5f0f, 0x3cf5, 0, EM, 0, 0, 0, 0, 0, 0, 0, 0, 0, DOWN, EM, UP, 0, 8, 2, 0, 0),
    hhea: u16(1, 0, UP, DOWN, 0, EM, 0, 0, EM, 1, 0, 0, 0, 0, 0, 0, 0, 1),
    hmtx: u16(EM, 0, 0),
    loca: u16(0, 0, 0),
    maxp: u16(1, 0, 2, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0, 0, 0),
  }
  const names = Object.keys(tables)
  const long = (n) => [n >>> 16, n & 0xffff]
  const sum = (bytes) => { let s = 0; bytes.forEach((b, i) => { s = (s + b * 2 ** (24 - 8 * (i % 4))) % 2 ** 32 }); return s }
  let at = 12 + 16 * names.length
  const places = names.map((name) => { const from = at; at += Math.ceil(tables[name].length / 4) * 4; return from })
  const file = new Uint8Array(at)
  file.set(u16(1, 0, names.length, 64, 2, names.length * 16 - 64))
  names.forEach((name, i) => {
    file.set([...name].map((c) => c.charCodeAt(0)), 12 + 16 * i)
    file.set(u16(...long(sum(tables[name])), ...long(places[i]), ...long(tables[name].length)), 16 + 16 * i)
    file.set(tables[name], places[i])
  })
  file.set(u16(...long((0xb1b0afba - sum(file) + 2 ** 32) % 2 ** 32)), places[names.indexOf('head')] + 8)
  return file
}

/** The font of the words: a number for each different letter of a face, its width, and the text it stands for when copied. */
function textFont(pdf) {
  const letters = new Map()                 // face and letter -> { id, text, width }
  const hex = (n) => n.toString(16).padStart(4, '0')
  const utf16 = (text) => Array.from({ length: text.length }, (_, i) => hex(text.charCodeAt(i))).join('')
  return {
    ref: pdf.context.nextRef(),
    /** -> { code, width }: the letter's number, and its width in ems. */
    letter(face, text, width) {
      const key = `${face} ${text}`
      if (!letters.has(key)) letters.set(key, { id: letters.size + 1, text, width: Math.max(1, Math.round(width * EM)) })
      const { id, width: units } = letters.get(key)
      return { code: hex(id), width: units / EM }
    },
    write() {
      const { context } = pdf
      const all = [...letters.values()]
      const maps = []
      for (let i = 0; i < all.length; i += 100) {
        const some = all.slice(i, i + 100)
        maps.push(`${some.length} beginbfchar`, ...some.map(({ id, text }) => `<${hex(id)}> <${utf16(text)}>`), 'endbfchar')
      }
      const toUnicode = context.register(context.flateStream(['/CIDInit /ProcSet findresource begin', '12 dict begin', 'begincmap',
        '/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def', '/CMapName /Adobe-Identity-UCS def', '/CMapType 2 def',
        '1 begincodespacerange', '<0000> <ffff>', 'endcodespacerange', ...maps, 'endcmap', 'CMapName currentdict /CMap defineresource pop', 'end', 'end'].join('\n')))
      const file = emptyFont()
      const descriptor = context.register(context.obj({ Type: 'FontDescriptor', FontName: FACE, Flags: 4, FontBBox: [0, DOWN, EM, UP], ItalicAngle: 0,
        Ascent: UP, Descent: DOWN, CapHeight: UP, StemV: 80, FontFile2: context.register(context.flateStream(file, { Length1: file.length })) }))
      const cid = context.register(context.obj({ Type: 'Font', Subtype: 'CIDFontType2', BaseFont: FACE, FontDescriptor: descriptor, DW: EM,
        CIDSystemInfo: { Registry: PDFString.of('Adobe'), Ordering: PDFString.of('Identity'), Supplement: 0 },
        W: [1, all.map(({ width }) => width)],
        CIDToGIDMap: context.register(context.flateStream(Uint8Array.from({ length: 2 * (all.length + 1) }, (_, i) => i % 2))) }))
      context.assign(this.ref, context.obj({ Type: 'Font', Subtype: 'Type0', BaseFont: FACE, Encoding: 'Identity-H', DescendantFonts: [cid], ToUnicode: toUnicode }))
    },
  }
}

/** laid: layoutDocument's pages, their letters placed (documentLetters.js); pictures: each page painted, a JPEG.
 *  -> the file's bytes. */
export async function documentPdf({ title, laid, pictures }) {
  const pdf = await PDFDocument.create()
  if (title) pdf.setTitle(String(title))
  const font = textFont(pdf)
  for (const [i, { height, ops }] of laid.pages.entries()) {
    const page = pdf.addPage(A4)
    const kx = A4[0] / laid.width, ky = A4[1] / height
    page.drawImage(await pdf.embedJpg(pictures[i]), { x: 0, y: 0, width: A4[0], height: A4[1] })
    page.node.setFontDictionary(PDFName.of(FACE), font.ref)
    const words = [beginText(), setTextRenderingMode(TextRenderingMode.Invisible)]
    for (const { letters, links, rtl, x, y: down } of ops) {
      if (!letters?.length) continue
      const size = parseFloat(letters[0].part.font.match(/([\d.]+)px/)[1])      // one size a line
      const y = round(A4[1] - down * ky)
      // One piece of text a line, exactly as wide as it is painted, and a space at its end: Chrome's PDF reader drops a
      // piece that is one empty letter wide (a "7" alone in a table).
      const space = { ...letters[0], text: ' ', width: size / 4 }
      const line = (rtl ? [{ ...space, x: letters[0].x - space.width }, ...letters] : [...letters, space])
        .map((l) => ({ ...l, ...font.letter(l.part.font.replace(/[\d.]+px/, ''), l.text, l.width / size), painted: l.width }))
      const total = (key) => line.reduce((sum, l) => sum + l[key], 0)
      words.push(setFontAndSize(FACE, round(size * kx)), setCharacterSqueeze(round(100 * total('painted') / (total('width') * size))),
        setTextMatrix(1, 0, 0, 1, round((x + line[0].x) * kx), y), showText(PDFHexString.of(line.map((l) => l.code).join(''))))
      for (const link of links) {
        page.node.addAnnot(pdf.context.register(pdf.context.obj({ Type: 'Annot', Subtype: 'Link', Border: [0, 0, 0], F: 4,
          Rect: [link.x * kx, y + DOWN / EM * size * ky, (link.x + link.width) * kx, y + UP / EM * size * ky].map(round),
          A: { S: 'URI', URI: PDFHexString.of(Array.from(new TextEncoder().encode(new URL(link.href).href), (b) => b.toString(16).padStart(2, '0')).join('')) } })))
      }
    }
    page.pushOperators(...words, endText())
  }
  font.write()
  return pdf.save()
}
