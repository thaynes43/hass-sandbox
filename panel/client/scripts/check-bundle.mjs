import { readdirSync, readFileSync } from 'node:fs'
import { join, posix, relative, sep } from 'node:path'
import { parseArgs } from 'node:util'
import { gzipSync } from 'node:zlib'
import postcss from 'postcss'
import ts from 'typescript'

const limits = { js: 60_000, css: 15_000, total: 150_000 }
const defaultPackagedLimit = 150_000
const manifestFile = '.vite/manifest.json'

/**
 * The files Home asks for only after a tap or at an address, by source or
 * by group. Every other file that Home imports later is counted as Home, with
 * all it needs, because a display loads it untouched: a grant, a reading or a
 * running timer is no tap. The ring's sound counts too, since a running timer loads
 * it where the sound is on. Name a file here only when one of those two starts it.
 */
const startedBy = {
  ...Object.fromEntries([
    'sheet', 'day', 'status', 'media', 'board', 'src/views/BoardDetail.svelte', 'src/views/BoardStudio.svelte',
    'src/views/CameraDetail.svelte', 'src/views/CountdownEditor.svelte', 'src/views/PhotoSettings.svelte',
    'src/core/notice-share.ts', 'src/views/MovieDismiss.svelte',
    'src/core/music-home.ts', 'src/core/music-volume.ts',
    'src/core/timer-send.ts',
  ].map((source) => [source, 'a tap on a card'])),
  // What a press on Home does, and Arrange. Home starts none of it by itself.
  common: 'the first touch',
  'src/views/Theme.svelte': 'a tap on the theme button, or a saved palette with a dress',
  'src/views/Room.svelte': 'the address of a room',
  'src/views/ConnectedRoom.svelte': 'the address of a room',
  'src/views/Diagnostics.svelte': 'its address',
  // Diagnostics with Music Assistant. A viewer has only the first, under its own name.
  apart: 'the address of Diagnostics, or a tap on Music Assistant',
}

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

// The view loader takes the view, the files it needs and the URL they are relative to. `viewNeeds` in
// vite.config.ts leaves that URL out, and then its list tells: nothing else takes an import() and a list.
function loadsView(call) {
  if (!ts.isCallExpression(call)) return false
  const [view, needs, url] = call.arguments
  if (url) return ts.isPropertyAccessExpression(url) && ts.isMetaProperty(url.expression) && url.name.text === 'url'
  return Boolean(needs) && ts.isArrayLiteralExpression(needs) && imports(view)
}
const imports = (node) => (ts.isCallExpression(node) && node.expression.kind === ts.SyntaxKind.ImportKeyword)
  || Boolean(ts.forEachChild(node, imports))

// A Vite preload callback runs with the enclosing loader. So do IIFEs and
// promise continuations. None of those create a separate navigation.
function runsWithParent(fn) {
  let expression = fn
  while (ts.isParenthesizedExpression(expression.parent)) expression = expression.parent
  const call = expression.parent
  if (!ts.isCallExpression(call)) return false
  if (call.expression === expression) return true
  if (ts.isPropertyAccessExpression(call.expression) && ['then', 'catch', 'finally'].includes(call.expression.name.text)) return true
  return call.arguments[0] === expression && loadsView(call)
}

// Vite emits relative preload paths in one literal table per module. Include
// explicit preloads even when the chunk has no corresponding static import.
function preloadTable(source, assets, name) {
  let paths
  function read(node) {
    if (ts.isArrayLiteralExpression(node)) {
      if (paths) throw new Error('Ambiguous bundle preload table')
      paths = node.elements.map((item) => localReference(assets, name, ts.isStringLiteralLike(item) ? item.text : null))
    }
    ts.forEachChild(node, read)
  }
  for (const statement of source.statements) {
    if (!ts.isVariableStatement(statement)) continue
    for (const declaration of statement.declarationList.declarations) {
      if (declaration.name.text === '__vite__mapDeps') read(declaration)
    }
  }
  return paths
}

function isBranch(node) {
  const { parent } = node
  if (ts.isIfStatement(parent)) return parent.expression !== node
  if (ts.isConditionalExpression(parent)) return parent.condition !== node
  if (ts.isBinaryExpression(parent) && parent.right === node) {
    return [ts.SyntaxKind.AmpersandAmpersandToken, ts.SyntaxKind.BarBarToken, ts.SyntaxKind.QuestionQuestionToken]
      .includes(parent.operatorToken.kind)
  }
  return ts.isCaseClause(node) || ts.isDefaultClause(node)
}

function moduleImports(assets, name, code) {
  const eager = new Set()
  const groups = new Map()
  const source = ts.createSourceFile(name, code, ts.ScriptTarget.Latest, true, ts.ScriptKind.JS)
  if (source.parseDiagnostics.length) throw new Error('Invalid bundle JavaScript')
  const table = preloadTable(source, assets, name)
  function add(target, specifier) {
    if (!specifier || !ts.isStringLiteralLike(specifier) || !/^(?:\/|\.\.?\/)/.test(specifier.text)) {
      throw new Error('Unresolved bundle JavaScript import')
    }
    target.add(localReference(assets, name, specifier.text, 'js'))
  }
  // Group imports in one loader branch (including Promise.all and the
  // timer/countdown pair). Module-level imports run at evaluation time.
  const topLevel = { roots: eager, preloads: eager }
  function loader(node) {
    if (node === source) return topLevel
    const independent = ts.isFunctionLike(node) && !runsWithParent(node)
    const parent = independent ? undefined : loader(node.parent)
    if (parent === topLevel || (parent && !isBranch(node))) return parent
    if (!groups.has(node)) groups.set(node, { roots: new Set(), preloads: new Set(), parent })
    return groups.get(node)
  }
  function visit(node) {
    if (ts.isImportDeclaration(node) || (ts.isExportDeclaration(node) && node.moduleSpecifier)) {
      add(eager, node.moduleSpecifier)
    } else if (ts.isCallExpression(node) && node.expression.kind === ts.SyntaxKind.ImportKeyword) {
      add(loader(node).roots, node.arguments[0])
    } else if (ts.isCallExpression(node) && node.expression.text === '__vite__mapDeps') {
      const indices = node.arguments[0]
      if (!indices || !ts.isArrayLiteralExpression(indices)) throw new Error('Invalid bundle preloads')
      const { preloads } = loader(node)
      for (const index of indices.elements) {
        if (!ts.isNumericLiteral(index) || !table?.[index.text]) throw new Error('Invalid bundle preload index')
        preloads.add(table[index.text])
      }
    } else if (loadsView(node) && node.arguments[1] && ts.isArrayLiteralExpression(node.arguments[1])) {
      // The list that `viewNeeds` in vite.config.ts writes in place of Vite's table.
      const { preloads } = loader(node)
      for (const file of node.arguments[1].elements) preloads.add(localReference(assets, name, ts.isStringLiteralLike(file) ? file.text : null))
    }
    ts.forEachChild(node, visit)
  }
  visit(source)
  const lazy = []
  for (const group of groups.values()) {
    if (!group.roots.size && !group.preloads.size) continue
    const roots = new Set()
    const preloads = new Set()
    for (let scope = group; scope; scope = scope.parent) {
      for (const root of scope.roots) roots.add(root)
      for (const file of scope.preloads) preloads.add(file)
    }
    if (!roots.size) throw new Error('Unassociated bundle preloads')
    lazy.push({ label: [...roots].sort().join(' + '), roots, targets: [...roots, ...preloads] })
  }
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
  const sources = new Map()
  if (!assets.has(manifestFile)) return { resources, sources }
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
    for (const kind of ['imports', 'dynamicImports']) {
      for (const key of entries(row, kind)) {
        if (typeof key !== 'string' || !Object.hasOwn(manifest, key)) throw new Error('Missing bundle manifest entry')
        if (kind === 'imports') files.add(localReference(assets, 'index.html', manifest[key]?.file))
      }
    }
    resources.set(name, files)
    sources.set(name, row.src ?? row.name)
  }
  return { resources, sources }
}

function eagerClosure(roots, graph) {
  const files = new Set(roots)
  for (const file of files) {
    for (const dependency of graph(file).eager) files.add(dependency)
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

/**
 * A dated exception the owner gave for a release. It names the size accepted for
 * Home's JavaScript and for the package, and never for anything else. It ends by
 * itself after its last day. `limits` and the packaged limit stay as they are.
 */
export function acceptedSizes(exception, today = new Date().toISOString().slice(0, 10)) {
  const { issue, from, until, accepted } = exception ?? {}
  const day = /^\d{4}-\d{2}-\d{2}$/
  if (!/^https:\/\/github\.com\/\S+\/issues\/\d+$/.test(issue ?? '') || !day.test(from ?? '') || !day.test(until ?? '') || until < from ||
      !accepted || !Object.entries(accepted).every(([name, size]) => ['homeJs', 'package'].includes(name) && Number.isSafeInteger(size) && size > 0)) {
    throw new BundleBudgetError('Invalid size exception')
  }
  return today <= until ? accepted : {}
}

/** Throws for a size over its limit. Gives back what is over a limit and within an accepted size. */
function enforce({ initial, packaged, onDemand }, packagedLimit, accepted = {}) {
  const excused = []
  function check(sizes, label, budget, target = '', excuse = {}) {
    for (const [asset, limit] of Object.entries(budget)) {
      if (sizes[asset] <= limit) continue
      const over = `${label} ${asset} is ${sizes[asset]} bytes gzip (limit ${limit})${target}`
      if (!(sizes[asset] <= excuse[asset])) throw new BundleBudgetError(over)
      excused.push(`${over}, accepted up to ${excuse[asset]}`)
    }
  }
  check(initial, 'Bundle', limits, '', { js: accepted.homeJs })
  for (const [target, sizes] of onDemand) check(sizes, 'On-demand bundle', limits, ` for ${target}`)
  check(packaged, 'Packaged bundle', { total: packagedLimit }, '', { total: accepted.package })
  return excused
}

export function measureBundle(directory) {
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
  const { resources, sources } = manifestResources(directory, assets)
  const imports = new Map()
  function graph(name) {
    if (!imports.has(name)) {
      const { type } = assets.get(name)
      const eager = new Set(resources.get(name))
      let lazy = []
      if (type === 'js') {
        const dependencies = moduleImports(assets, name, readFileSync(join(directory, name), 'utf8'))
        for (const dependency of dependencies.eager) eager.add(dependency)
        lazy = dependencies.lazy
      } else if (type === 'css') {
        for (const dependency of stylesheetImports(assets, name, readFileSync(join(directory, name), 'utf8'))) eager.add(dependency)
      }
      imports.set(name, { eager, lazy })
    }
    return imports.get(name)
  }

  const initialFiles = eagerClosure(roots, graph)
  // Add what Home asks for by itself, and what that asks for in turn.
  const homeFiles = new Set(initialFiles)
  const started = new Map()
  const untouched = (name, group) => homeFiles.has(name) && [...group.roots].some((root) => !Object.hasOwn(startedBy, sources.get(root) ?? ''))
  for (const name of homeFiles) {
    for (const group of graph(name).lazy) {
      if (!untouched(name, group)) continue
      const files = [...eagerClosure(group.targets, graph)].filter((file) => !homeFiles.has(file))
      if (files.length) started.set([...group.roots].map((root) => sources.get(root) ?? root).sort().join(' + '), sizesOf(files, assets))
      for (const file of files) homeFiles.add(file)
    }
  }
  // Discover nested loaders, but stop each individual traversal at the next
  // loader boundary. Returning to the main module must not open its siblings.
  const discovered = new Set(initialFiles)
  const paths = new Map()
  for (const name of discovered) {
    for (const group of graph(name).lazy) {
      const { label, targets } = group
      if (untouched(name, group)) {
        for (const file of targets) discovered.add(file)
        continue
      }
      // Two call sites for the same target may specify different preloads.
      if (!paths.has(label)) paths.set(label, new Set())
      const files = paths.get(label)
      for (const file of eagerClosure(targets, graph)) {
        if (!initialFiles.has(file)) files.add(file)
        discovered.add(file)
      }
    }
  }
  const onDemand = new Map()
  for (const [label, files] of paths) onDemand.set(label, { ...sizesOf(files, assets), files: [...files] })
  // Reserve unproven output in Home. Only actual eager files can be assumed
  // warm on a subsequent navigation. A missing manifest proves no exclusions.
  const complete = [...discovered].every((name) => assets.get(name).type !== 'js' || resources.has(name))
  const lazyFiles = new Set(complete ? [...discovered].filter((name) => !homeFiles.has(name)) : [])
  const initial = sizesOf([...assets.keys()].filter((name) => !lazyFiles.has(name)), assets)
  const packaged = sizesOf(assets.keys(), assets)
  return { js: initial.js, css: initial.css, total: packaged.total, initial, packaged, assets, initialFiles, homeFiles, started, lazyFiles, onDemand }
}

/**
 * Source modules that must load when a sheet's file does not, with the build
 * they are in. Each may load Home and these shared files, and nothing else. A
 * module has a manifest row of its own, or its group in `vite.config.ts` has.
 * Without either it was merged into another file.
 */
const independent = {
  both: ['src/views/Theme.svelte', 'src/views/Diagnostics.svelte', 'src/shell/arrange.ts'],
  controls: ['src/views/TimerAlarm.svelte', 'src/core/timer-chime.ts'],
}
const groupOf = {
  'src/views/Diagnostics.svelte': 'apart', 'src/shell/arrange.ts': 'common',
  'src/views/TimerAlarm.svelte': 'timers', 'src/core/timer-chime.ts': 'timers',
}
const sharedFiles = ['index', 'rolldown-runtime', 'common', 'theme-names', 'timers']
/** What a press does, such as Stop on a ringing timer. `load-view.ts` waits for all styles of a file and fails with them. */
const acts = ['common', 'timers']

export function checkIndependent(directory, { controls = false } = {}) {
  const manifest = JSON.parse(readFileSync(join(directory, manifestFile), 'utf8'))
  const sources = controls ? [...independent.both, ...independent.controls] : independent.both
  for (const source of sources) {
    const own = manifest[source] ? source : Object.keys(manifest).find((key) => groupOf[source] && manifest[key].name === groupOf[source])
    if (!own) throw new BundleBudgetError(`${source} has no file of its own`)
    const needed = new Set([own])
    for (const key of needed) {
      const row = manifest[key]
      if (!row) throw new Error('Missing bundle manifest entry')
      if (key !== own && !sharedFiles.includes(row.name)) {
        throw new BundleBudgetError(`${source} needs the file "${row.name}", so it fails when that file does`)
      }
      if (acts.includes(row.name) && row.css?.length) {
        throw new BundleBudgetError(`The file "${row.name}" has styles, so a press fails when they do`)
      }
      for (const next of row.imports ?? []) needed.add(next)
    }
  }
  return sources
}

/** A proof build (`svelte-runtime.ts`) works like any other, but it stops the page to report a finding. */
function checkReleasable(directory) {
  for (const file of readdirSync(join(directory, 'assets'))) {
    if (file.endsWith('.js') && readFileSync(join(directory, 'assets', file), 'utf8').includes('__PANEL_SVELTE_PROOF__')) {
      throw new BundleBudgetError('This is a proof build. Build again without VITE_PANEL_SVELTE_PROOF.')
    }
  }
}

function validateLimit(limit) {
  if (!Number.isSafeInteger(limit) || limit <= 0) throw new BundleBudgetError('Expected a positive packaged byte limit')
}

export function checkBundle(directory, { packagedLimit = defaultPackagedLimit, accepted } = {}) {
  validateLimit(packagedLimit)
  const proof = measureBundle(directory)
  return { ...proof, excused: enforce(proof, packagedLimit, accepted) }
}

async function main() {
  const { checkLeakage } = await import('./check-leakage.mjs')
  let output, packagedLimit, controls, exception
  try {
    const { values } = parseArgs({ options: { controls: { type: 'boolean' }, 'packaged-limit': { type: 'string' }, exception: { type: 'string' } } })
    controls = values.controls ?? false
    output = controls ? 'dist-controls' : 'dist'
    packagedLimit = Number(values['packaged-limit'] ?? defaultPackagedLimit)
    validateLimit(packagedLimit)
    if (values.exception) exception = JSON.parse(readFileSync(values.exception, 'utf8'))
  } catch {
    console.error('Expected [--controls] [--packaged-limit=BYTES] [--exception=FILE] with a positive integer limit and a JSON file')
    return 1
  }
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
    const proof = measureBundle(output)
    const { initial, packaged, onDemand, started } = proof
    console.log(`Home gzip bytes — JS ${initial.js}, CSS ${initial.css}, total ${initial.total}`)
    for (const [source, sizes] of started) {
      console.log(`Of these, loaded without a tap — ${source}, JS ${sizes.js}, CSS ${sizes.css}, total ${sizes.total}`)
    }
    for (const [target, sizes] of onDemand) {
      console.log(`On-demand gzip bytes — ${target}, JS ${sizes.js}, CSS ${sizes.css}, total ${sizes.total}`)
    }
    console.log(`Packaged gzip bytes — JS ${packaged.js}, CSS ${packaged.css}, total ${packaged.total} (limit ${packagedLimit})`)
    let failed = 0
    for (const check of [
      () => {
        const excused = enforce(proof, packagedLimit, exception && acceptedSizes(exception))
        const mark = process.env.GITHUB_ACTIONS ? '::warning title=Over a size limit::' : 'WARNING: '
        for (const line of excused) console.warn(`${mark}${line} until ${exception.until} (${exception.issue}, ${exception.work})`)
      },
      () => checkReleasable(output),
      () => console.log(`Independent of the sheets — ${checkIndependent(output, { controls }).join(', ')}`),
    ]) {
      try {
        check()
      } catch (error) {
        if (!(error instanceof BundleBudgetError)) throw error
        console.error(error.message)
        failed = 1
      }
    }
    return failed
  } catch {
    console.error('Bundle size check failed')
    return 1
  }
}

if (import.meta.main) process.exitCode = await main()
