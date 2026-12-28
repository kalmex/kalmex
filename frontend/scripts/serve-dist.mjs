// Serve the production build the way a host does: compressed (brotli or gzip), long-cached assets,
// every other address answered with the app (it routes in the browser). Used by the first-load speed
// test so the measurement includes compression like the real deploy.
//   node scripts/serve-dist.mjs [port]
import http from 'node:http'
import { readFileSync, existsSync, statSync } from 'node:fs'
import { join, extname, normalize, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'
import zlib from 'node:zlib'

const TYPES = { '.html': 'text/html; charset=utf-8', '.js': 'text/javascript', '.css': 'text/css', '.svg': 'image/svg+xml',
  '.woff2': 'font/woff2', '.woff': 'font/woff', '.png': 'image/png', '.json': 'application/json', '.wasm': 'application/wasm', '.webp': 'image/webp' }
const COMPRESS = new Set(['.html', '.js', '.css', '.svg', '.json'])

export function serveDist({ root = join(dirname(fileURLToPath(import.meta.url)), '..', 'dist'), port = 0 } = {}) {
  const cache = new Map()
  const server = http.createServer((req, res) => {
    const url = new URL(req.url, 'http://local')
    let file = normalize(join(root, decodeURIComponent(url.pathname)))
    if (!file.startsWith(root) || !existsSync(file) || statSync(file).isDirectory()) file = join(root, 'index.html')
    const ext = extname(file)
    const accept = String(req.headers['accept-encoding'] || '')
    const enc = COMPRESS.has(ext) ? (accept.includes('br') ? 'br' : accept.includes('gzip') ? 'gzip' : '') : ''
    const key = `${file}|${enc}`
    if (!cache.has(key)) {
      const raw = readFileSync(file)
      cache.set(key, enc === 'br' ? zlib.brotliCompressSync(raw) : enc === 'gzip' ? zlib.gzipSync(raw, { level: 9 }) : raw)
    }
    const body = cache.get(key)
    res.writeHead(200, {
      'Content-Type': TYPES[ext] || 'application/octet-stream',
      'Cache-Control': url.pathname.startsWith('/assets/') ? 'public, max-age=31536000, immutable' : 'no-cache',
      ...(enc ? { 'Content-Encoding': enc } : {}),
      'Content-Length': body.length
    })
    res.end(body)
  })
  return new Promise((resolve) => server.listen(port, '127.0.0.1', () => resolve({ server, port: server.address().port, close: () => new Promise((r) => server.close(r)) })))
}

const isMain = process.argv[1] && fileURLToPath(import.meta.url).toLowerCase() === process.argv[1].toLowerCase()
if (isMain) serveDist({ port: Number(process.argv[2] || 5190) }).then(({ port }) => console.log(`serving dist on http://127.0.0.1:${port}`))
