// Several files as one ZIP, stored as they are (a JPG does not get smaller): the pages of a document saved as JPG arrive in
// one download (shareFiles.js says why). Loaded only when there is more than one page.
const TABLE = Uint32Array.from({ length: 256 }, (_, n) => { for (let i = 0; i < 8; i += 1) n = n & 1 ? 0xedb88320 ^ (n >>> 1) : n >>> 1; return n })
const crc = (bytes) => { let c = ~0; for (const b of bytes) c = TABLE[(c ^ b) & 255] ^ (c >>> 8); return ~c >>> 0 }
/** Numbers as bytes, the low byte first; each is [value, how many bytes]. */
const le = (...numbers) => Uint8Array.from(numbers.flatMap(([value, size]) => Array.from({ length: size }, (_, i) => Math.floor(value / 256 ** i) % 256)))

/** files: [File] -> one File of the given name that holds them. */
export async function zipFile(files, name, now = new Date()) {
  const time = now.getHours() * 2048 + now.getMinutes() * 32 + Math.floor(now.getSeconds() / 2)
  const day = (now.getFullYear() - 1980) * 512 + (now.getMonth() + 1) * 32 + now.getDate()
  const parts = [], list = []
  let at = 0, listed = 0
  for (const file of files) {
    const bytes = new Uint8Array(await file.arrayBuffer()), title = new TextEncoder().encode(file.name)
    // version 2.0, names in UTF-8, not compressed, the time, the check sum, the size twice, the name's length, nothing extra
    const about = le([20, 2], [2048, 2], [0, 2], [time, 2], [day, 2], [crc(bytes), 4], [bytes.length, 4], [bytes.length, 4], [title.length, 2], [0, 2])
    parts.push(le([0x04034b50, 4]), about, title, bytes)
    list.push(le([0x02014b50, 4], [20, 2]), about, le([0, 2], [0, 2], [0, 2], [0, 4], [at, 4]), title)
    at += 30 + title.length + bytes.length
    listed += 46 + title.length
  }
  const end = le([0x06054b50, 4], [0, 4], [files.length, 2], [files.length, 2], [listed, 4], [at, 4], [0, 2])
  return new File([...parts, ...list, end], name, { type: 'application/zip' })
}
