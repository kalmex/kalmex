// The ZIP of a document's JPG pages holds every page as it is, under its own name, and says so the way every reader expects.
import assert from 'node:assert/strict'
import test from 'node:test'
import { zipFile } from './documentZip.js'

test('every file stands in the ZIP under its name, whole, with its check sum', async () => {
  const names = ['Bakery waste 1.jpg', '\u05D3\u05D5\u05D7 2.jpg']
  const zip = await zipFile([new File(['123456789'], names[0]), new File(['page two'], names[1])], 'Bakery waste.zip', new Date(2026, 11, 26, 13, 45, 30))
  assert.deepEqual([zip.name, zip.type], ['Bakery waste.zip', 'application/zip'])
  const bytes = Buffer.from(await zip.arrayBuffer())
  const end = bytes.length - 22
  assert.equal(bytes.readUInt32LE(end), 0x06054b50)
  assert.equal(bytes.readUInt16LE(end + 10), 2)
  let at = bytes.readUInt32LE(end + 16)
  assert.equal(at + bytes.readUInt32LE(end + 12), end, 'the list ends where the end record starts')
  const found = names.map(() => {
    assert.equal(bytes.readUInt32LE(at), 0x02014b50)
    assert.equal(bytes.readUInt16LE(at + 8) & 2048, 2048, 'names are UTF-8')
    assert.deepEqual([bytes.readUInt16LE(at + 12), bytes.readUInt16LE(at + 14)], [13 << 11 | 45 << 5 | 15, 46 << 9 | 12 << 5 | 26])
    const [sum, size, length, from] = [bytes.readUInt32LE(at + 16), bytes.readUInt32LE(at + 24), bytes.readUInt16LE(at + 28), bytes.readUInt32LE(at + 42)]
    const name = bytes.toString('utf8', at + 46, at + 46 + length)
    assert.equal(bytes.readUInt32LE(from), 0x04034b50)
    assert.equal(bytes.toString('utf8', from + 30, from + 30 + length), name)
    at += 46 + length
    return [name, bytes.toString('utf8', from + 30 + length, from + 30 + length + size), sum.toString(16)]
  })
  assert.deepEqual(found.map(([name, text]) => [name, text]), [[names[0], '123456789'], [names[1], 'page two']])
  assert.equal(found[0][2], 'cbf43926', 'the known check sum of 123456789')
})
