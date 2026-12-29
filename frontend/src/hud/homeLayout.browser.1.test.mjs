import test from 'node:test'
import { checkHomeStage } from './homeLayoutSweep.mjs'
import { limit } from '../testLimit.mjs'

const timeout = limit(290000)
test('home layout: discover HUD edges and corners (real browser)', { timeout },
  ({ signal }) => checkHomeStage(0, signal))
