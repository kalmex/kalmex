// Run the app on this computer with nothing else: the local sign-in stand-in and the dev server
// together. Open http://localhost:5173; the confirmation and reset "emails" are at
// http://127.0.0.1:54321/__dev/outbox. Stop with Ctrl+C.
import { spawn } from 'node:child_process'
import { join, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'

const root = join(dirname(fileURLToPath(import.meta.url)), '..')
const shell = process.platform === 'win32'
const kids = [
  spawn(process.execPath, ['scripts/local-auth.mjs'], { cwd: root, stdio: 'inherit', env: { ...process.env, LOCAL_AUTH_SITE_URL: 'http://localhost:5173' } }),
  // the stand-in also answers the backend's account and business routes (scripts/local-backend.mjs)
  spawn('npx', ['vite', '--port', '5173'], { cwd: root, stdio: 'inherit', shell, env: { ...process.env, VITE_BACKEND_WS_URL: process.env.VITE_BACKEND_WS_URL || 'ws://127.0.0.1:54321/ws/chat' } })
]
const stop = () => { for (const k of kids) k.kill(); process.exit(0) }
process.on('SIGINT', stop)
process.on('SIGTERM', stop)
for (const k of kids) k.on('exit', (code) => { if (code) stop() })
