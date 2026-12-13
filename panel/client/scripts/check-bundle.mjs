import { readdirSync, readFileSync } from 'node:fs'
import { extname, join } from 'node:path'
import { gzipSync } from 'node:zlib'

// These provisional ceilings cover the entire scaffold output.
const limits = { js: 60_000, css: 15_000, total: 150_000 }

export function checkBundle(directory) {
  if (readFileSync(join(directory, 'index.html')).length === 0) {
    throw new Error('Bundle index is empty')
  }

  const sizes = { js: 0, css: 0, total: 0 }
  let hasJavaScript = false
  const files = readdirSync(directory, { recursive: true, withFileTypes: true })
  for (const file of files) {
    if (!file.isFile()) continue

    const bytes = readFileSync(join(file.parentPath, file.name))
    const compressed = gzipSync(bytes).length
    sizes.total += compressed
    switch (extname(file.name)) {
      case '.js':
        sizes.js += compressed
        hasJavaScript ||= bytes.length > 0
        break
      case '.css':
        sizes.css += compressed
        break
    }
  }

  if (!hasJavaScript) throw new Error('Bundle has no nonempty JavaScript')

  for (const [asset, limit] of Object.entries(limits)) {
    if (sizes[asset] > limit) {
      throw new Error(`Bundle ${asset} is ${sizes[asset]} bytes gzip (limit ${limit})`)
    }
  }
  return sizes
}

if (import.meta.main) {
  const { js, css, total } = checkBundle('dist')
  console.log(`Bundle gzip bytes — JS ${js}, CSS ${css}, total ${total}`)
}
