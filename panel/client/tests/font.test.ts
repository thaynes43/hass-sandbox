import assert from 'node:assert/strict'
import { readdirSync, readFileSync } from 'node:fs'
import { test } from 'node:test'
import { brotliDecompressSync } from 'node:zlib'

const client = new URL('../', import.meta.url)

/** The characters a WOFF2 file has a form for. Only its `cmap` table is read, which WOFF2 never rewrites. */
function characters(file: Buffer): Set<number> {
  const TAGS = ['cmap', 'head', 'hhea', 'hmtx', 'maxp', 'name', 'OS/2', 'post', 'cvt ', 'fpgm', 'glyf', 'loca', 'prep', 'CFF ', 'VORG', 'EBDT', 'EBLC', 'gasp']
  assert.equal(file.toString('latin1', 0, 4), 'wOF2')
  let at = 48
  const length = (): number => {
    let value = 0
    for (;;) {
      const byte = file[at++]
      value = value * 128 + (byte & 127)
      if (byte < 128) return value
    }
  }
  let start = 0
  let cmap = -1
  for (let left = file.readUInt16BE(12); left; left--) {
    const flags = file[at++]
    const known = TAGS[flags & 63]
    if ((flags & 63) === 63) at += 4
    const plain = length()
    // Outlines are rewritten unless their version is 3, every other table only when its version is not 0.
    const rewritten = known === 'glyf' || known === 'loca' ? flags >> 6 !== 3 : flags >> 6 !== 0
    if (known === 'cmap') cmap = start
    start += rewritten ? length() : plain
  }
  const table = brotliDecompressSync(file.subarray(at, at + file.readUInt32BE(20))).subarray(cmap)
  const found = new Set<number>()
  for (let index = 0; index < table.readUInt16BE(2); index++) {
    const part = table.subarray(table.readUInt32BE(8 + index * 8))
    if (part.readUInt16BE(0) !== 4) continue
    const size = part.readUInt16BE(6)
    for (let item = 0; item < size; item += 2) {
      const [last, first] = [part.readUInt16BE(14 + item), part.readUInt16BE(16 + size + item)]
      for (let code = first; code <= last && code < 0xffff; code++) found.add(code)
    }
  }
  return found
}

const font = characters(readFileSync(new URL('src/styles/Roboto.woff2', client)))

// Signs the published font never had. The display's own font has always drawn them.
const BORROWED = '→←↑↓★▾▸↻≤≥'

test('the font has every sign the panel writes itself', () => {
  const missing = new Map<string, string>()
  for (const folder of ['src/', '../gateway/panel_gateway/']) {
    const root = new URL(folder, client)
    for (const name of readdirSync(root, { recursive: true, encoding: 'utf8' }).filter((file) => /\.(ts|svelte|css|py)$/.test(file))) {
      for (const sign of readFileSync(new URL(name, root), 'utf8').matchAll(/[^\p{Cc}\p{Cf}]/gu)) {
        if (!font.has(sign[0].codePointAt(0)!) && !BORROWED.includes(sign[0])) missing.set(sign[0], folder + name)
      }
    }
  }
  assert.deepEqual([...missing], [])
})

test('the font has every letter, digit and mark of a Western European text and of the Board', () => {
  const wanted = [...Array.from({ length: 95 }, (_, index) => index + 32), ...Array.from({ length: 64 }, (_, index) => index + 192)].map((code) => String.fromCodePoint(code))
  wanted.push(...'Œœ–—‘’“”•…′″°²³½¼¾±·×÷¡¿«»£€¥¢§©®™')
  assert.deepEqual(wanted.filter((sign) => !font.has(sign.codePointAt(0)!)), [])
})
