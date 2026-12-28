import test from 'node:test'
import { walkPartition } from './outgoing.walk.mjs'

export const partition = walkPartition(import.meta.url, (...args) => test(...args), ['message', 'retry', 'stop', 'decide'], 'storedWaiting')
