import { resolve } from 'node:path'

export default async function* testTimes(events) {
  for await (const { type, data } of events) {
    // Parent durations already include their subtests.
    if ((type === 'test:pass' || type === 'test:fail') && data.nesting === 0 && data.file) {
      // Emit each result so the watchdog can stop the suite without losing completed timings.
      yield JSON.stringify([resolve(data.file), data.details.duration_ms, type === 'test:pass']) + '\n'
    }
  }
}
