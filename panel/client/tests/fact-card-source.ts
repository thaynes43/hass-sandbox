import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

export const factCard = readFileSync(new URL('../src/views/FactCard.svelte', import.meta.url), 'utf8')
export const facts = readFileSync(new URL('../src/views/Facts.svelte', import.meta.url), 'utf8')

export function assertFactCard(view: string, mount: RegExp): void {
  assert.match(view, /^\s*import FactCard from '\.\/FactCard\.svelte'$/m)
  assert.match(view, mount)
  assert.equal(factCard.match(/data-testid="detail-\{entry\.key\}"/g)?.length, 1)
  assert.match(factCard, /<article class="card fact" class:gone=\{entry\.gone\} data-testid="detail-\{entry\.key\}" data-tone=\{shown\.tone\}>\s*<h2>\{entry\.label\}<\/h2>/)
}
