import { readdirSync, readFileSync } from 'node:fs'
import { extname, join } from 'node:path'
import { gzipSync } from 'node:zlib'

// These provisional ceilings cover the entire scaffold output.
const limits = { js: 60_000, css: 15_000, total: 150_000 }

class BundleBudgetError extends Error {}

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
      throw new BundleBudgetError(`Bundle ${asset} is ${sizes[asset]} bytes gzip (limit ${limit})`)
    }
  }
  return sizes
}

async function main() {
  const { checkLeakage } = await import('./check-leakage.mjs')
  const { source, bundle, error } = checkLeakage(process.cwd())
  if (error) {
    console.error(`Leakage check — ${error}`)
    return 1
  }

  console.log(`Leakage coverage — source files ${source.files}, bundle files ${bundle.files}`)
  const literal = source.findings.credentialLiterals + bundle.findings.credentialLiterals
  const urls = source.findings.sensitiveUrls + bundle.findings.sensitiveUrls
  const logging = source.findings.sensitiveLogging + bundle.findings.sensitiveLogging
  if (literal || urls || logging) {
    console.error(`Leakage findings by file — credential literals ${literal}, sensitive URLs ${urls}, sensitive logging ${logging}`)
    return 1
  }

  try {
    const { js, css, total } = checkBundle('dist')
    console.log(`Bundle gzip bytes — JS ${js}, CSS ${css}, total ${total}`)
    return 0
  } catch (error) {
    console.error(error instanceof BundleBudgetError ? error.message : 'Bundle size check failed')
    return 1
  }
}

if (import.meta.main) process.exitCode = await main()
