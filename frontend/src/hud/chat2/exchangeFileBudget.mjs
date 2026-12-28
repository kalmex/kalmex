import { basename } from 'node:path'
import { performance } from 'node:perf_hooks'
import { fileURLToPath } from 'node:url'

// Prints how long the file took beside its timeout. The timeout itself is what fails a test that hangs: how fast this
// computer is says nothing about the screen.
export function timedExchangeFile(url, timeout, body) {
  const file = basename(fileURLToPath(url))
  return async (test) => {
    const start = performance.now()
    try {
      await body(test)
    } finally {
      console.log(`exchange file time: ${file} ${((performance.now() - start) / 1000).toFixed(3)}s of ${timeout / 1000}s`)
    }
  }
}
