import { test } from 'node:test'
import assert from 'node:assert/strict'
import { canManage } from './roles.js'

test('only owners and admins can change business settings', () => {
  assert.equal(canManage('owner'), true)
  assert.equal(canManage('admin'), true)
  assert.equal(canManage('member'), false)
  assert.equal(canManage('unknown'), false)
})
