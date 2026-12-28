import test from 'node:test'
import { timedExchangeFile } from './exchangeFileBudget.mjs'
import { checkSizeStage } from './exchangeSizeStages.mjs'

const timeout = 400000
test('chat size sweep: discover switch edges and corners (real browser)', { timeout },
  timedExchangeFile(import.meta.url, timeout, ({ signal }) => checkSizeStage(4, signal)))
