import { readdirSync, readFileSync } from 'node:fs'
import { join, posix, relative, sep } from 'node:path'
import { gzipSync } from 'node:zlib'
import postcss from 'postcss'
import ts from 'typescript'

const limits = { js: 60_000, css: 15_000, total: 150_000 }
const manifestFile = '.vite/manifest.json'

class BundleBudgetError extends Error {}

function assetType(name) {
  switch (posix.extname(name).toLowerCase()) {
    case '.js':
    case '.mjs':
    case '.cjs': return 'js'
    case '.css': return 'css'
    default: return 'other'
  }
}

function localReference(assets, from, reference, type) {
  // Vite emits literal local paths. Refuse unresolved, external and ambiguous URLs.
  if (typeof reference !== 'string' || !/^\/?[\w./-]+$/.test(reference) || reference.startsWith('//')) {
    throw new Error('Invalid bundle asset reference')
  }
  const name = reference.startsWith('/')
    ? posix.normalize(reference.slice(1))
    : posix.join(posix.dirname(from), reference)
  const asset = assets.get(name)
  if (!asset || (type && asset.type !== type)) throw new Error('Missing or invalid bundle asset')
  return name
}

function htmlRoots(html, assets) {
  const roots = new Set()
  let hasJavaScript = false
  // Read the external script and link tags in the generated Vite index. The
  // Panel index uses neither inline scripts nor a base URL.
  const tags = /<(script|link|base)(?=[\s/>])((?:"[^"]*"|'[^']*'|[^'">])*)>/gi
  for (const [, tag, attrs] of html.replace(/<!--[\s\S]*?-->/g, '').matchAll(tags)) {
    const attributes = new Map()
    for (const [, name, double, single, bare] of attrs.matchAll(/\s+([^\s"'<>/=]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'<>]+)))?/g)) {
      const key = name.toLowerCase()
      if (attributes.has(key)) throw new Error('Duplicate bundle index attribute')
      attributes.set(key, double ?? single ?? bare)
    }
    switch (tag.toLowerCase()) {
      case 'base': throw new Error('Unexpected bundle index base URL')
      case 'script': {
        const name = localReference(assets, 'index.html', attributes.get('src'), 'js')
        hasJavaScript ||= assets.get(name).decoded > 0
        roots.add(name)
        break
      }
      case 'link': {
        const rel = new Set(attributes.get('rel')?.toLowerCase().split(/\s+/))
        if (rel.has('stylesheet')) roots.add(localReference(assets, 'index.html', attributes.get('href'), 'css'))
        else if (rel.has('modulepreload')) roots.add(localReference(assets, 'index.html', attributes.get('href'), 'js'))
        else if (rel.has('preload') || rel.has('prefetch')) roots.add(localReference(assets, 'index.html', attributes.get('href')))
      }
    }
  }
  if (!hasJavaScript) throw new Error('Bundle has no nonempty JavaScript')
  return roots
}

function moduleImports(assets, name, code) {
  const eager = new Set()
  const lazy = new Set()
  const source = ts.createSourceFile(name, code, ts.ScriptTarget.Latest, false, ts.ScriptKind.JS)
  if (source.parseDiagnostics.length) throw new Error('Invalid bundle JavaScript')
  function add(target, specifier) {
    if (!specifier || !ts.isStringLiteralLike(specifier) || !/^(?:\/|\.\.?\/)/.test(specifier.text)) {
      throw new Error('Unresolved bundle JavaScript import')
    }
    target.add(localReference(assets, name, specifier.text, 'js'))
  }
  function visit(node) {
    if (ts.isImportDeclaration(node) || (ts.isExportDeclaration(node) && node.moduleSpecifier)) {
      add(eager, node.moduleSpecifier)
    } else if (ts.isCallExpression(node) && node.expression.kind === ts.SyntaxKind.ImportKeyword) {
      add(lazy, node.arguments[0])
    }
    ts.forEachChild(node, visit)
  }
  visit(source)
  return { eager, lazy }
}

function stylesheetImports(assets, name, code) {
  const files = new Set()
  postcss.parse(code).walkAtRules(/^import$/i, ({ params }) => {
    const value = params.match(/^(?:url\(\s*)?(?:"([^"]+)"|'([^']+)'|([^\s)]+))/i)
    files.add(localReference(assets, name, value?.[1] ?? value?.[2] ?? value?.[3], 'css'))
  })
  return files
}

function manifestResources(directory, assets) {
  const resources = new Map()
  if (!assets.has(manifestFile)) return resources
  const manifest = JSON.parse(readFileSync(join(directory, manifestFile), 'utf8'))
  if (!manifest || typeof manifest !== 'object' || Array.isArray(manifest)) throw new Error('Invalid bundle manifest')
  function entries(row, key) {
    if (!Object.hasOwn(row, key)) return []
    if (!Array.isArray(row[key])) throw new Error('Invalid bundle manifest entry')
    return row[key]
  }
  for (const row of Object.values(manifest)) {
    if (!row || typeof row !== 'object' || Array.isArray(row)) throw new Error('Invalid bundle manifest entry')
    const name = localReference(assets, 'index.html', row.file)
    const files = resources.get(name) ?? new Set()
    for (const css of entries(row, 'css')) files.add(localReference(assets, 'index.html', css, 'css'))
    for (const asset of entries(row, 'assets')) files.add(localReference(assets, 'index.html', asset, 'other'))
    for (const key of [...entries(row, 'imports'), ...entries(row, 'dynamicImports')]) {
      if (typeof key !== 'string' || !Object.hasOwn(manifest, key)) throw new Error('Missing bundle manifest entry')
    }
    resources.set(name, files)
  }
  return resources
}

function reachable(roots, graph, includeDynamic = false) {
  const files = new Set(roots)
  for (const file of files) {
    const { eager, lazy } = graph(file)
    for (const dependency of eager) files.add(dependency)
    if (includeDynamic) for (const dependency of lazy) files.add(dependency)
  }
  return files
}

function sizesOf(files, assets) {
  const sizes = { js: 0, css: 0, total: 0 }
  for (const name of files) {
    const { type, gzip } = assets.get(name)
    sizes.total += gzip
    if (type !== 'other') sizes[type] += gzip
  }
  return sizes
}

function enforce(sizes, label) {
  for (const [asset, limit] of Object.entries(limits)) {
    if (sizes[asset] > limit) {
      throw new BundleBudgetError(`${label} ${asset} is ${sizes[asset]} bytes gzip (limit ${limit})`)
    }
  }
}

export function checkBundle(directory) {
  const html = readFileSync(join(directory, 'index.html'), 'utf8')
  if (!html.length) throw new Error('Bundle index is empty')
  const assets = new Map()
  for (const file of readdirSync(directory, { recursive: true, withFileTypes: true })) {
    if (file.isDirectory()) continue
    if (!file.isFile()) throw new Error('Unexpected bundle file type')
    const path = join(file.parentPath, file.name)
    const name = relative(directory, path).split(sep).join('/')
    const bytes = readFileSync(path)
    assets.set(name, { type: assetType(name), gzip: gzipSync(bytes).length, decoded: bytes.length })
  }
  const roots = htmlRoots(html, assets)
  const resources = manifestResources(directory, assets)
  const imports = new Map()
  function graph(name) {
    if (!imports.has(name)) {
      const { type } = assets.get(name)
      const eager = new Set(resources.get(name))
      const lazy = new Set()
      if (type === 'js') {
        const dependencies = moduleImports(assets, name, readFileSync(join(directory, name), 'utf8'))
        for (const dependency of dependencies.eager) eager.add(dependency)
        for (const dependency of dependencies.lazy) lazy.add(dependency)
      } else if (type === 'css') {
        for (const dependency of stylesheetImports(assets, name, readFileSync(join(directory, name), 'utf8'))) eager.add(dependency)
      }
      imports.set(name, { eager, lazy })
    }
    return imports.get(name)
  }

  const initialFiles = reachable(roots, graph)
  const allReachable = reachable(roots, graph, true)
  // An asset may leave the initial budget only when an actual dynamic import
  // from the index reaches it and no eager path does. Charge all unproven output
  // conservatively, including builds missing Vite's resource associations.
  const lazyFiles = new Set(assets.has(manifestFile) ? [...allReachable].filter((name) => !initialFiles.has(name)) : [])
  const initial = sizesOf([...assets.keys()].filter((name) => !lazyFiles.has(name)), assets)
  const { total } = sizesOf(assets.keys(), assets)
  const { js, css } = initial
  enforce({ js, css, total }, 'Bundle')

  const onDemand = new Map()
  for (const name of allReachable) {
    for (const target of graph(name).lazy) {
      if (onDemand.has(target)) continue
      const files = [...reachable([target], graph, true)].filter((file) => !initialFiles.has(file))
      const sizes = sizesOf(files, assets)
      enforce(sizes, 'On-demand bundle')
      onDemand.set(target, { ...sizes, files })
    }
  }
  return { js, css, total, assets, initialFiles, lazyFiles, onDemand }
}

async function main() {
  const { checkLeakage } = await import('./check-leakage.mjs')
  const output = process.argv[2] === '--controls' ? 'dist-controls' : 'dist'
  const { source, bundle, error } = checkLeakage(process.cwd(), output)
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
    const { js, css, total, onDemand } = checkBundle(output)
    console.log(`Bundle gzip bytes — initial JS ${js}, initial CSS ${css}, build total ${total}`)
    for (const [target, sizes] of onDemand) {
      console.log(`On-demand gzip bytes — ${target}, JS ${sizes.js}, CSS ${sizes.css}, total ${sizes.total}`)
    }
    return 0
  } catch (error) {
    console.error(error instanceof BundleBudgetError ? error.message : 'Bundle size check failed')
    return 1
  }
}

if (import.meta.main) process.exitCode = await main()
