import test from 'node:test'
import { timedExchangeFile } from './exchangeFileBudget.mjs'
import { checkSizeStage } from './exchangeSizeStages.mjs'

const timeout = 400000
test('chat size sweep: initial viewport draws, group 3 (real browser)', { timeout },
  timedExchangeFile(import.meta.url, timeout, ({ signal }) => checkSizeStage(2, signal)))
