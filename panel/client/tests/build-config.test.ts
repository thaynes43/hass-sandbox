import assert from 'node:assert/strict'
import { test } from 'node:test'
import type { UserConfig } from 'vite'
import config from '../vite.config.ts'

test('the build targets chrome134 and leaves out the modulepreload polyfill it does not need', () => {
  assert.equal(typeof config, 'function')
  const resolved = (config as (env: { command: 'build'; mode: string }) => UserConfig)({ command: 'build', mode: 'production' })
  assert.equal(resolved.build?.target, 'chrome134')
  assert.deepEqual(resolved.build?.modulePreload, { polyfill: false })
})
