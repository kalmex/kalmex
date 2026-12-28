import test from 'node:test'
// The generated tap walk starting with a new tap. Each other tap start runs in its own file.
import { walkPartition } from './outgoing.walk.mjs'

export const partition = walkPartition(import.meta.url, (...args) => test(...args), ['tap'], 'new')
