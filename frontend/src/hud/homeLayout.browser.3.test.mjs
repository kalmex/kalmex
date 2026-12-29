import test from 'node:test'
import { checkHomeStage } from './homeLayoutSweep.mjs'
import { limit } from '../testLimit.mjs'

const timeout = limit(290000)
test('home layout: draw every planned size (real browser)', { timeout },
  ({ signal }) => checkHomeStage(2, signal))
