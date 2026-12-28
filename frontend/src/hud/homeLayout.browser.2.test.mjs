import test from 'node:test'
import { checkHomeStage } from './homeLayoutSweep.mjs'

const timeout = 290000
test('home layout: discover phone edges and corners (real browser)', { timeout },
  ({ signal }) => checkHomeStage(1, signal))
