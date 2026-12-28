import { createHash } from 'node:crypto'
import { readdirSync, readFileSync } from 'node:fs'
import { join, posix, relative } from 'node:path'
import { fileURLToPath } from 'node:url'
import { svelte } from '@sveltejs/vite-plugin-svelte'
import { type CompileOptions, VERSION as svelteVersion } from 'svelte/compiler'
import { minify } from 'terser'
import ts from 'typescript'
import { defineConfig, type ESTree, loadEnv, type Plugin, Visitor } from 'vite'
import { cssNames } from './css-names.ts'
import { iconSprite } from './icon-sprite.ts'
import { svelteRuntime } from './svelte-runtime.ts'

const root = fileURLToPath(new URL('.', import.meta.url))
const deepStateFlag = '__PANEL_SVELTE_DEEP_STATE__'
const eventNames = '__PANEL_SVELTE_EVENTS__'
const sveltePackage = '/node_modules/svelte/'
const clientRuntime = `${sveltePackage}src/internal/client/`

/**
 * The build's version: the Panel release plus a digest of everything the build
 * is made from (sources, index, lockfile, this config and the `VITE_` build
 * variables). It is known before bundling, so the same value can be compiled
 * into the client and written to `version.json`. It changes whenever the
 * served client can.
 */
function buildVersion(env: Record<string, string>): string {
  const files = ['css-names.ts', 'icon-sprite.ts', 'index.html', 'package-lock.json', 'svelte-runtime.ts', 'vite.config.ts']
  for (const entry of readdirSync(join(root, 'src'), { recursive: true, withFileTypes: true })) {
    if (entry.isFile()) files.push(relative(root, join(entry.parentPath, entry.name)).replaceAll('\\', '/'))
  }
  const digest = createHash('sha256')
  for (const name of files.sort()) {
    digest.update(`${name}\0`)
    digest.update(readFileSync(join(root, name)))
    digest.update('\0')
  }
  for (const key of Object.keys(env).sort()) digest.update(`${key}=${env[key]}\0`)
  const release = readFileSync(join(root, '..', 'VERSION'), 'utf8').trim()
  return `${release}+${digest.digest('hex').slice(0, 12)}`
}

/** Emits `version.json` beside the index, holding the version compiled into the client. */
function versionFile(version: string, controls: boolean): Plugin {
  return {
    name: 'panel-version-file',
    apply: 'build',
    generateBundle() {
      if (controls) this.emitFile({ type: 'asset', fileName: '.room-controls', source: '1' })
      this.emitFile({ type: 'asset', fileName: 'version.json', source: `${JSON.stringify({ version })}\n` })
    },
  }
}

/** Does this compiled module need more than Svelte's ordinary two-argument state setter? */
export function usesDeepState(code: string): boolean {
  const module = ts.createSourceFile('component.js', code, ts.ScriptTarget.Latest, true, ts.ScriptKind.JS)
  const imports = module.statements.filter(ts.isImportDeclaration).filter((statement) =>
    ts.isStringLiteral(statement.moduleSpecifier) && statement.moduleSpecifier.text === 'svelte/internal/client')
  const binding = imports[0]?.importClause?.namedBindings
  if (imports.length !== 1 || !binding || !ts.isNamespaceImport(binding)) return true
  const bindingName = binding.name.text

  function visit(node: ts.Node): boolean | undefined {
    if (!ts.isIdentifier(node) || node.text !== bindingName) return ts.forEachChild(node, visit)
    const member = node.parent
    if (ts.isNamespaceImport(member)) return
    if (!ts.isPropertyAccessExpression(member) || member.expression !== node) return true
    // `prop` can proxy a bindable value. Keep the normal runtime if a module
    // uses that helper, requests a proxy explicitly, or takes the setter itself.
    if (member.name.text === 'prop' || member.name.text === 'proxy') return true
    if (member.name.text !== 'set') return
    const call = member.parent
    if (!ts.isCallExpression(call) || call.expression !== member || call.arguments.length !== 2 ||
      call.arguments.some(ts.isSpreadElement)) return true
  }

  return ts.forEachChild(module, visit) ?? false
}

// Svelte calls these after every element it has filled, to keep its place in markup that a server
// has rendered, or to clean up after such markup. The Panel mounts on an empty page, where each
// returns at once, but a call to nothing still takes its bytes 700 times.
const whileHydrating = {
  'dom/hydration.js': ['reset', 'next'],
  'dom/elements/attributes.js': ['remove_input_defaults'],
  'dom/elements/events.js': ['replay_events'],
  'dom/elements/misc.js': ['remove_textarea_child'],
}

/** Does this function of Svelte's do nothing at all unless it hydrates? */
export function onlyHydrates(code: string, name: string): boolean {
  const module = ts.createSourceFile('runtime.js', code, ts.ScriptTarget.Latest, false, ts.ScriptKind.JS)
  const found = module.statements.filter(ts.isFunctionDeclaration).find(statement => statement.name?.text === name)
  // A default runs before the body, so it may only be a plain value.
  if (!found?.parameters.every(parameter => ts.isIdentifier(parameter.name) && (!parameter.initializer || ts.isLiteralExpression(parameter.initializer)))) return false
  const body = found.body?.statements
  const first = body?.[0]
  if (!first || !ts.isIfStatement(first) || first.elseStatement) return false
  const { expression, thenStatement } = first
  // if (!hydrating) return
  if (ts.isPrefixUnaryExpression(expression) && expression.operator === ts.SyntaxKind.ExclamationToken) {
    return ts.isIdentifier(expression.operand) && expression.operand.text === 'hydrating' && ts.isReturnStatement(thenStatement) && !thenStatement.expression
  }
  // if (hydrating && …) { … }, and nothing after it
  const flag = ts.isBinaryExpression(expression) && expression.operatorToken.kind === ts.SyntaxKind.AmpersandAmpersandToken ? expression.left : expression
  return body.length === 1 && ts.isIdentifier(flag) && flag.text === 'hydrating'
}

/** The calls the build leaves out, as the compiled components write them. */
export function callsToLeaveOut(read = (file: string) => readFileSync(join(root, clientRuntime, file), 'utf8')): string[] {
  const index = ts.createSourceFile('index.js', read('index.js'), ts.ScriptTarget.Latest, false, ts.ScriptKind.JS)
  return Object.entries(whileHydrating).flatMap(([file, names]) => {
    const code = read(file)
    const exported = index.statements.flatMap(statement => ts.isExportDeclaration(statement) &&
      statement.moduleSpecifier && ts.isStringLiteral(statement.moduleSpecifier) && statement.moduleSpecifier.text === `./${file}` &&
      statement.exportClause && ts.isNamedExports(statement.exportClause) ? statement.exportClause.elements : [])
    for (const name of names) {
      if (!exported.some(item => item.name.text === name && !item.propertyName) || !onlyHydrates(code, name)) {
        throw new Error(`Svelte's ${name} may do more than hydrate. Revalidate the calls the Panel leaves out after upgrading Svelte`)
      }
    }
    return names.map(name => `$.${name}`)
  })
}

interface Cut { from: number; to: number; text: string }

/** Writes `text` in place of each part. The places are those of the code as it came. */
function withCuts(code: string, cuts: Cut[]): string {
  let next = code.length
  for (const { from, to, text } of cuts.sort((a, b) => b.from - a.from)) {
    if (to > next) throw new Error('One change to the compiled code stands inside another')
    code = code.slice(0, from) + text + code.slice(to)
    next = from
  }
  return code
}

/**
 * Shortens what the compiler writes for each element of a view: the mark that a node holds text,
 * which Svelte asks for only when it hydrates, the end tags that a template ends with, which the
 * HTML parser adds by itself, and the list of a component's slots. The panel passes snippets, and
 * only `<slot>` and `$$slots` read that list, so the build stops when a view uses one of them.
 * A button's `type="button"` goes too: it only keeps a button from sending the form around it, and
 * the build stops when a view has a form. A library build (`page` is false) keeps the types: only
 * tests make one, and one of their views has a form.
 */
export function mountOnly(code: string, page = true): string {
  const cuts: Cut[] = []
  function visit(node: ts.Node): void {
    ts.forEachChild(node, visit)
    if (ts.isPropertyAssignment(node) && ts.isIdentifier(node.name) && node.name.text === '$$slots') {
      const { properties } = node.parent
      const before = properties[properties.indexOf(node) - 1]
      // Never the first: the compiler writes it after the snippets that it lists.
      if (before) cuts.push({ from: before.end, to: node.end, text: '' })
    }
    if (!ts.isCallExpression(node) || !ts.isPropertyAccessExpression(node.expression)) return
    const { expression: { expression: owner, name }, arguments: args } = node
    if (!ts.isIdentifier(owner) || owner.text !== '$') return
    if (name.text === 'slot' || name.text === 'sanitize_slots') throw new Error('The build leaves out the list of slots. Pass a snippet instead')
    const [first] = args
    const last = args.at(-1)
    if (['child', 'only_child', 'first_child', 'sibling'].includes(name.text)) {
      if (args.length > 1 && last?.kind === ts.SyntaxKind.TrueKeyword) cuts.push({ from: args[args.length - 2].end, to: last.end, text: '' })
      // They differ only while hydrating.
      if (name.text === 'only_child') cuts.push({ from: name.end - name.text.length, to: name.end, text: 'child' })
    }
    if (name.text === 'from_html' && first && ts.isNoSubstitutionTemplateLiteral(first)) {
      const html = first.getText()
      if (page && html.includes('<form')) throw new Error('The build leaves out type="button", which a button in a form needs')
      const [closing] = /(?:<\/[\w-]+>)*`$/.exec(html)!
      cuts.push({ from: first.end - closing.length, to: first.end, text: '`' })
      if (page) for (const { 0: { length }, index } of html.matchAll(/(?<=<button(?: [\w-]+(?:="[^"]*")?)*) type="button"(?=[ >])/g)) {
        cuts.push({ from: first.getStart() + index, to: first.getStart() + index + length, text: '' })
      }
    }
  }
  visit(ts.createSourceFile('component.js', code, ts.ScriptTarget.Latest, true, ts.ScriptKind.JS))
  return withCuts(code, cuts)
}

/**
 * A component keeps the stores it reads in an object of its own, which the compiler fills by name:
 * `$.store_get(live, '$live', $$stores)`. Nothing else reads that object, so its keys are numbers here.
 */
export function storeKeys(code: string): string {
  const names: string[] = []
  return code.replace(/'(\$\w+)'(?=, \$\$stores\))/g, (_, name: string) => {
    if (!names.includes(name)) names.push(name)
    return String(names.indexOf(name))
  })
}

/**
 * Shortens three things that the compiler writes for cases which the panel does not have.
 * - A handler that is not a function written in place, `onclick={close}`, is called with the element
 *   as `this` and with all arguments. An event has one, and no handler here reads `this`.
 * - Each parameter of a snippet has a default. It goes where the snippet is only drawn by its name,
 *   and every one of these places passes that parameter.
 * - `{#each rows as [key, name]}` first makes a list of a row that is none. Every row here is one
 *   (`to_array` in svelte-runtime.ts), so the row itself takes the name of that list.
 */
export function asCalled(code: string): string {
  const file = ts.createSourceFile('component.js', code, ts.ScriptTarget.Latest, true, ts.ScriptKind.JS)
  const cuts: Cut[] = []
  const snippets: { name: string; parameters: readonly ts.ParameterDeclaration[] }[] = []
  // How many parameters each place passes that names it. One that hands it on passes none for certain.
  const passed = new Map<string, number>()
  function visit(node: ts.Node): void {
    ts.forEachChild(node, visit)
    if (ts.isFunctionExpression(node) && node.parameters[0]?.getText() === '...$$args') {
      const [call] = node.body.statements
      const handler = call && /^([^]+)\?\.apply\(this, \$\$args\);$/.exec(call.getText())?.[1]
      if (!handler || node.body.statements.length > 1) throw new Error('Revalidate the handlers of the Panel after upgrading Svelte')
      cuts.push({ from: node.getStart(), to: node.end, text: `($$event) => ${handler}?.($$event)` })
    }
    if (ts.isArrowFunction(node) && ts.isBlock(node.body)) {
      const [first] = node.body.statements
      const [, list, row] = /^var (\$\$array\w*) = \$\.derived\(\(\) => \$\.to_array\(\$\.get\((\$\$item)\), \d+\)\);$/.exec(first?.getText() ?? '') ?? []
      const item = node.parameters.find(({ name }) => name.getText() === row)
      if (first && list && item) {
        const reads = (part: ts.Node): boolean => ts.isIdentifier(part) ? part.text === row :
          !(ts.isArrowFunction(part) && part.parameters.some(({ name }) => name.getText() === row)) && !!ts.forEachChild(part, reads)
        if (node.body.statements.slice(1).some(reads)) throw new Error('Revalidate the lists of the Panel after upgrading Svelte')
        cuts.push({ from: item.getStart(), to: item.end, text: list }, { from: first.getStart(), to: first.end, text: '' })
      }
    }
    if (!ts.isIdentifier(node)) return
    const { parent } = node
    if (ts.isVariableDeclaration(parent) && parent.name === node) {
      const made = parent.initializer
      if (made && ts.isArrowFunction(made) && made.parameters[0]?.getText() === '$$anchor') snippets.push({ name: node.text, parameters: made.parameters })
    } else if (!(ts.isPropertyAccessExpression(parent) && parent.name === node)) {
      const count = ts.isCallExpression(parent) && parent.expression === node && !parent.arguments.some(ts.isSpreadElement) ? parent.arguments.length : 0
      passed.set(node.text, Math.min(passed.get(node.text) ?? Infinity, count))
    }
  }
  visit(file)
  for (const { name, parameters } of snippets) {
    for (const { initializer, name: { end } } of parameters.slice(0, passed.get(name) ?? 0)) {
      if (initializer?.getText() === '$.noop') cuts.push({ from: end, to: initializer.end, text: '' })
    }
  }
  return withCuts(code, cuts)
}

/**
 * Takes the list of events that a view wants to hear at the root out of its code and into `heard`.
 * The build writes one list for all views into Svelte's own file, and mount listens to it. A list
 * that is written in another way stays where it is and works as before.
 */
export function collectEvents(code: string, heard: Set<string>): string {
  return code.replace(/^\$\.delegate\(\[((?:\s*'\w+',?)+)\s*\]\);$/gm, (_, names: string) => {
    for (const [name] of names.matchAll(/\w+/g)) heard.add(name)
    return ''
  })
}

/**
 * Puts the templates of all views in a file next to one another: after its code, or in the file that
 * draws Home where the last of them stands. They are the same markup again and again, and gzip
 * finds a repetition the cheaper the nearer it is. A template is only read when its component is
 * drawn, and nothing but main.ts draws one while a file loads.
 */
export function templatesTogether(code: string, drawsHome: boolean): string {
  const { statements } = ts.createSourceFile('chunk.js', code, ts.ScriptTarget.Latest, false, ts.ScriptKind.JS)
  const templates = statements.filter(statement => {
    if (!ts.isVariableStatement(statement) || statement.declarationList.declarations.length !== 1) return false
    const made = statement.declarationList.declarations[0]?.initializer
    return made && ts.isCallExpression(made) && ts.isIdentifier(made.expression) && /^from_html(\$\d+)?$/.test(made.expression.text) &&
      made.arguments[0] && ts.isNoSubstitutionTemplateLiteral(made.arguments[0]) && made.arguments.slice(1).every(ts.isNumericLiteral)
  })
  const last = drawsHome ? templates.at(-1) : statements.findLast(statement => !ts.isExportDeclaration(statement))
  const place = last?.end ?? 0
  let kept = '', moved = '', at = 0
  for (const { pos, end } of templates) {
    kept += code.slice(at, pos)
    moved += code.slice(pos, end)
    at = end
  }
  return kept + code.slice(at, place) + moved + code.slice(place)
}

// Compress Home together, then the views that open over it. A file of its own
// for every sheet costs each one a fresh gzip window, an import list and more
// requests on its first tap, so what is used together shares a file. Rolldown keeps
// everything not named here apart: rooms and Theme. A module goes to the
// first group that claims it, together with whatever it imports that no group before
// it holds. So the parts that several groups use must stand first.
const views = (names: string) => new RegExp(`/src/views/(${names})[^/]*\\.svelte$`)
const styles = (names: string) => new RegExp(`/src/views/(${names})\\w*\\.svelte\\?.*type=style`)
// Svelte's index lists these for every page, but only a field one can type in or pick
// from uses them, and Home has none. The tag already covers all that Home imports, so
// its group need not follow the imports a second time and bring them back.
const fields = /\/svelte\/src\/internal\/client\/dom\/elements\/bindings\/(input|select)\.js$/
export const chunkGroups = [
  { name: 'panel-initial', priority: 4, tags: ['$initial' as const], test: (id: string) => !fields.test(id), includeDependenciesRecursively: false },
  // Theme and Diagnostics name the palettes. Theme itself is a file of its own, because a display with
  // a dressed palette loads it, with the dresses' styles, as soon as it starts, and must not bring
  // all that the first touch needs. So the names stand before that file.
  { name: 'theme-names', priority: 3, test: /\/src\/core\/theme-choices\.ts$/ },
  // What the first touch loads, and every sheet: what a press on Home does (it sends and follows the
  // finger), how cards change places, and small parts that Diagnostics shares with the sheets. It must
  // keep working when nothing else can load, so no view with styles of its own may join: a press would
  // wait for those styles and fail with them. The size check looks for that. This stands before every
  // other group with a component: Svelte's index names the form fields too, so the first component
  // would take them along.
  { name: 'common', priority: 3, test: new RegExp(`${fields.source}|/src/(core/(layout-change|card-actions|photo-play|timer-(send|actions)|notice-(share|tile)|music-(home|sheet|volume))\\.ts|shell/arrange\\.ts|views/(Facts|ArrangeBar)\\.svelte)$`) },
  // The two views beside the sheets. They open when a sheet cannot load.
  { name: 'apart', priority: 3, test: views('Diagnostics|MusicAssistant') },
  // What Home loads by itself once a timer runs, with the sound of a ring. It counts as Home.
  // The Timers sheet draws some of the same parts, so it takes this file along.
  { name: 'timers', priority: 3, test: /\/src\/(core\/timer-(facts|chime)\.ts|views\/(device-press\.ts|TimerAlarm.*\.svelte))$/ },
  // The styles of the views in two files, because one tap may load 15,000 bytes of them: apart
  // they are many small ones, which compress worse. Those of Calendar, Schedule and Lunch are with
  // the rooms' and not in a third file, which would take 1,000 bytes more in the package.
  // A view that a sheet and a room or two sheets share stays out: its styles belong with the
  // sheet file, which both load too.
  { name: 'room-styles', priority: 3, test: new RegExp(`/src/styles/(room|yard)\\.css$|${styles('Room|Device(Tile|Detail)|ColorWheel|Calendar|School|Lunch').source}`) },
  { name: 'sheet-styles', priority: 3, test: styles('Access|Board|Camera|Climate|Countdown|DeviceActions|Health|Movie|MusicControls|Notice|NowPlaying|Photo|TimerDetail|Weather') },
  // The sheet itself, and whatever else two or more views use.
  { name: 'sheet', priority: 2, minShareCount: 2 },
  { name: 'day', priority: 1, test: views('Calendar|School|Lunch') },
  { name: 'status', priority: 1, test: views('(Weather|Climate|Health|Notice|Access)Detail') },
  { name: 'media', priority: 1, test: views('NowPlaying|Movie|Camera|PhotoSettings') },
  // The Board, and the timers with their editor. The sheets of the status group leave the editor no room in one tap.
  { name: 'board', priority: 1, test: views('Board(Detail|Studio)|(Timer|Countdown)(Detail|Editor)') },
]

/**
 * Rolldown takes a `.then()` that directly follows an `import()` into the function it hands to the
 * view loader. That function never runs when the styles of the view are missing, and then nothing
 * tells the view: its sheet would say "Opening…" for ever. This puts a `.then()` that also handles
 * failure back behind the loader, where the source has it.
 */
export function failuresOutside(code: string): string {
  const moves: [then: number, load: number, end: number][] = []
  const visit = (node: ts.Node): void => {
    ts.forEachChild(node, visit)
    if (!ts.isCallExpression(node)) return
    const [view, files] = node.arguments
    if (!view || !ts.isArrowFunction(view) || !files || !ts.isIdentifier(files) || !files.text.startsWith('__VITE_PRELOAD__')) return
    const { body } = view
    if (ts.isCallExpression(body) && body.arguments.length > 1 && ts.isPropertyAccessExpression(body.expression) &&
      body.expression.name.text === 'then') moves.push([body.expression.expression.end, body.end, node.end])
  }
  visit(ts.createSourceFile('chunk.js', code, ts.ScriptTarget.Latest, true, ts.ScriptKind.JS))
  // Each move keeps the length of its call, so an outer one still finds its place after an inner one.
  for (const [then, load, end] of moves.sort((a, b) => b[0] - a[0])) {
    code = code.slice(0, then) + code.slice(load, end) + code.slice(then, load) + code.slice(end)
  }
  return code
}

/**
 * A file that holds several views gives out each one as an object of its exports. Rolldown makes these objects
 * with a helper, which gets a file of its own that every first touch has to load. This writes each object where
 * it stands: `{ get default() { return Detail } }`. Code that uses the helper in another way keeps it.
 */
export function ownExports(code: string): string {
  const cuts: Cut[] = []
  let uses = 0, known = 0
  function visit(node: ts.Node): void {
    ts.forEachChild(node, visit)
    if (ts.isIdentifier(node) && node.text === '__exportAll') uses += 1
    if (ts.isImportDeclaration(node)) {
      const names = node.importClause?.namedBindings
      if (!names || !ts.isNamedImports(names) || names.elements.length !== 1 || names.elements[0]!.name.text !== '__exportAll') return
      known += 1
      cuts.push({ from: node.pos, to: node.end, text: '' })
    } else if (ts.isCallExpression(node) && ts.isIdentifier(node.expression) && node.expression.text === '__exportAll') {
      const [object] = node.arguments
      if (node.arguments.length !== 1 || !object || !ts.isObjectLiteralExpression(object)) return
      const getters = object.properties.map((item) => ts.isPropertyAssignment(item) && ts.isIdentifier(item.name) && ts.isArrowFunction(item.initializer) &&
        !item.initializer.parameters.length && ts.isIdentifier(item.initializer.body) ? `get ${item.name.text}() { return ${item.initializer.body.text} }` : '')
      if (getters.includes('')) return
      known += 1
      cuts.push({ from: node.expression.end - node.expression.text.length, to: node.end, text: `{ ${getters.join(', ')} }` })
    }
  }
  visit(ts.createSourceFile('chunk.js', code, ts.ScriptTarget.Latest, false, ts.ScriptKind.JS))
  if (known !== uses) return code
  return withCuts(code, cuts)
}

/** Applies `ownExports` to every file, and takes out the helper's own file once none asks for it. */
export function withoutExportHelper(): Plugin {
  return {
    name: 'panel-without-export-helper',
    apply: 'build',
    enforce: 'post',
    // It gives no map of what it changes, so a build with source maps keeps the helper.
    renderChunk: (code, _chunk, { sourcemap }) => sourcemap ? null : ownExports(code),
    generateBundle(_options, bundle) {
      const files = Object.values(bundle).filter((file) => file.type === 'chunk')
      const helper = files.find(({ name }) => name === 'rolldown-runtime')
      if (!helper) return
      const path = helper.fileName.split('/').at(-1)!
      if (!files.some(({ code }) => code.includes(path))) delete bundle[helper.fileName]
    },
  }
}

const viewLoader = join(root, 'src/shell/load-view.ts')

/** Specializes the production browser bundle for a mounted SPA that never hydrates server markup. */
export function browserRuntime(): Plugin {
  const events = new Set<string>()
  let page = true
  return {
    name: 'panel-browser-runtime',
    apply: 'build',
    enforce: 'post',
    applyToEnvironment: (environment) => environment.config.consumer === 'client',
    configResolved: ({ build }) => { page = !build.lib },
    config(config) {
      // Keep Vite's single-file IIFE output for the browser test drivers.
      if (config.build?.lib) return
      return { build: { rolldownOptions: {
        treeshake: { manualPureFunctions: callsToLeaveOut() },
        output: { codeSplitting: { groups: chunkGroups } },
      } } }
    },
    transform(code, id) {
      if (id === '\0vite/preload-helper.js') {
        // Every import() calls this helper. The Panel has a smaller one for the browser it targets.
        if (!code.includes('export const __vitePreload = ')) this.error('Revalidate the Panel view loader after upgrading Vite')
        return `import { loadView } from ${JSON.stringify(viewLoader)}\nexport const __vitePreload = loadView`
      }
      // They only declare functions. Rolldown would have Home load their file for the
      // sake of what they import in turn, and Home has all of that already.
      if (fields.test(id)) return { moduleSideEffects: false }
      if (id.endsWith(`${clientRuntime}dom/hydration.js`)) {
        // main.ts uses mount. Svelte's mutable flag otherwise retains hydration branches.
        const flag = 'export let hydrating = false;'
        const setter = '\thydrating = value;'
        if (!code.includes(flag) || !code.includes(setter)) {
          this.error('Revalidate the Panel hydration setting after upgrading Svelte')
        }
        return code.replace(flag, 'export const hydrating = false;').replace(
          setter,
          "if (value) throw new Error('This Panel build uses client-side mounting')",
        )
      }
      // Read for this Svelte. Another version keeps what its compiler wrote until someone has checked it.
      if (svelteVersion === '5.61.0' && id.endsWith('.svelte')) return collectEvents(storeKeys(asCalled(mountOnly(code, page))), events)
      if (svelteVersion === '5.61.0' && id.endsWith(`${clientRuntime}dom/elements/events.js`)) {
        const list = 'export const all_registered_events = new Set();'
        if (!code.includes(list)) this.error('Revalidate the Panel event names after upgrading Svelte')
        return code.replace(list, `export const all_registered_events = new Set(${eventNames});`)
      }
      if (svelteVersion === '5.61.0' && id.endsWith(`${clientRuntime}reactivity/sources.js`)) {
        // The generic setter keeps the proxy implementation alive even when
        // every component assigns scalar or replacement state. Settle the
        // flag only after the complete compiled module graph is available.
        // Use the stock setter when upgrading to an unaudited Svelte runtime.
        const wrap = 'let new_value = should_proxy ? proxy(value) : value;'
        if (!code.includes(wrap)) {
          this.error('Revalidate the Panel raw-state setting after upgrading Svelte')
        }
        return code.replace(wrap, `let new_value = should_proxy && ${deepStateFlag} ? proxy(value) : value;`)
      }
    },
    renderChunk(rendered, { isEntry }) {
      const loads = rendered.includes('__VITE_PRELOAD__') ? failuresOutside(rendered) : rendered
      const code = templatesTogether(loads, isEntry).replace(eventNames, JSON.stringify([...events].sort()))
      if (!code.includes(deepStateFlag)) return code
      const needed = Array.from(this.getModuleIds()).some((id) => {
        if (id.includes(sveltePackage)) return false
        const module = this.getModuleInfo(id)
        if (!module?.importedIds.some((dependency) => dependency.includes(clientRuntime))) return false
        return module.code === null || usesDeepState(module.code)
      })
      return code.replaceAll(deepStateFlag, String(needed))
    },
  }
}

/**
 * The names that Rolldown gives to exports. No minifier may give them to anything else at the top of a file,
 * and `sharedNames` none that the file uses in another place already. The 26 small letters are not among them:
 * they save more inside the functions. `$` stands in every `${`.
 */
const capitals = [...'ABCDEFGHIJKLMNOPQRSTUVWXYZ_']
export const exportNames = [...capitals, ...[...capitals, ...'$abcdefghijklmnopqrstuvwxyz'].flatMap((first) => [...'tnri'].map((second) => first + second))]
  .filter((name) => name !== 'in')

/**
 * A lazy file calls what it takes from Home by the name under which Home exports it: `import{An}`, where
 * each file had a letter of its own (`import{An as n}`, `import{An as r}`). So the lists of imports are
 * shorter, and the same call reads the same in every file.
 *
 * Only names inside a file change, and Terser changes them, which knows what each one stands for. The files
 * still agree on exports and imports as Rolldown wrote them. Should a new Rolldown name exports in another
 * way, the files are as large as before and as right.
 */
export function sharedNames(): Plugin {
  return {
    name: 'panel-shared-names',
    apply: 'build',
    renderChunk: {
      // After Terser has compressed the file: it weighs the length of names, so before that it would write other code.
      order: 'post',
      async handler(code, { isEntry }, { sourcemap }, { chunks }) {
        const home = `./${Object.values(chunks).find((chunk) => chunk.isEntry)?.fileName.split('/').at(-1)}`
        const props: Record<string, string> = {}, uses = new Map<string, number>(), program = this.parse(code)
        new Visitor({ Identifier: ({ name }) => { uses.set(name, (uses.get(name) ?? 0) + 1) } }).visit(program)
        const share = (local: string, name: ESTree.ModuleExportName) => {
          // Terser does not see that a file has this name for something else. Such a file keeps a letter of its own.
          if ('name' in name && exportNames.includes(name.name) && uses.get(name.name) === 1) props[`$${local}`] = name.name
        }
        for (const node of program.body) {
          if (node.type === 'ExportNamedDeclaration' && isEntry) {
            for (const { local, exported } of node.specifiers) if ('name' in local) share(local.name, exported)
          } else if (node.type === 'ImportDeclaration' && node.source.value === home) {
            const names = node.specifiers.filter((name) => name.type === 'ImportSpecifier')
            for (const { local, imported } of names) share(local.name, imported)
            if (names.length && !names.some(({ imported }) => 'name' in imported && exportNames.includes(imported.name))) this.warn('Rolldown names exports in another way now, see `exportNames`')
          }
        }
        // Terser keeps a shared name free wherever the file uses it. A function that does not may call something else so.
        const { code: named = code, map } = await minify(code, { module: true, compress: false, mangle: true, nameCache: { vars: { props } }, sourceMap: Boolean(sourcemap) })
        return { code: named, map: map as string | undefined }
      },
    },
  }
}

/**
 * Writes beside each `import()` the files that its view needs, for `load-view.ts`: its script and the
 * scripts and styles that come with it. Vite does the same with a table in every file, and names Home's own
 * script and styles there too. Those are on the page before any view, so they never load anything.
 *
 * The order is Vite's, because the last of two equal rules wins. This runs before Vite, which only looks at
 * files that still have an open place. So it keeps a file with an import() that this does not know, and all
 * of a build with source maps.
 */
export function viewNeeds(): Plugin {
  return {
    name: 'panel-view-needs',
    apply: 'build',
    // After Vite has taken out the scripts that only stood for styles.
    enforce: 'post',
    generateBundle(_options, bundle) {
      const collect = (name: string, seen: Set<string>): string[] => {
        const file = bundle[name]
        if (file?.type !== 'chunk' || seen.has(name)) return []
        seen.add(name)
        return [name, ...file.imports.flatMap((other) => collect(other, seen)), ...file.viteMetadata!.importedCss]
      }
      const files = Object.values(bundle).filter((file) => file.type === 'chunk')
      const loader = files.find(({ moduleIds }) => moduleIds.includes(viewLoader))
      const home = new Set<string>()
      for (const { fileName, isEntry } of files) if (isEntry) collect(fileName, home)
      const imported = (node: ts.Node): ts.Node | undefined => ts.isCallExpression(node) && node.expression.kind === ts.SyntaxKind.ImportKeyword
        ? node.arguments[0] : ts.forEachChild(node, imported)
      for (const file of files) {
        if (file.map) continue
        // Vite leaves a comment where such a script was asked for.
        file.code = file.code.replace(/\/\* empty css +\*\//g, '')
        if (!file.code.includes('__VITE_PRELOAD__')) continue
        const folder = posix.dirname(file.fileName), lists: { from: number; to: number; text: string }[] = []
        let known = true
        const visit = (node: ts.Node): void => {
          ts.forEachChild(node, visit)
          if (!ts.isCallExpression(node)) return
          const [view, mark, from] = node.arguments
          if (!view || !mark || !ts.isIdentifier(mark) || !mark.text.startsWith('__VITE_PRELOAD__')) return
          // Without an import() the view is in this file already.
          const target = imported(view)
          const name = target && ts.isStringLiteralLike(target) ? posix.join(folder, target.text) : ''
          if (target && bundle[name]?.type !== 'chunk') known = false
          const needs = [...new Set(collect(name, new Set([file.fileName, ...home])))].map((need) => `\`./${posix.relative(folder, need)}\``)
          // The import() itself asks for a view's own script. It only needs a name when it has to wait for styles or brings other scripts.
          // The loader takes names from its own folder without being told where they are.
          const near = from && loader && posix.dirname(loader.fileName) === folder
          lists.push({ from: mark.end - mark.text.length, to: (near ? from : mark).end, text: `[${needs.length > 1 ? needs.join() : ''}]` })
        }
        visit(ts.createSourceFile('chunk.js', file.code, ts.ScriptTarget.Latest, false, ts.ScriptKind.JS))
        if (known) for (const { from, to, text } of lists.sort((a, b) => b.from - a.from)) file.code = file.code.slice(0, from) + text + file.code.slice(to)
      }
    },
  }
}

// Short, deterministic scope classes for the client, `_a` to `_Z` and then `_aa`. They stand some 2,800
// times in the build. Assign in filename order so parallel compilation cannot change output or create
// collisions. Only a component with styles of its own needs one.
export function componentScope(): NonNullable<CompileOptions['cssHash']> {
  const letters = 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ'
  const components = readdirSync(join(root, 'src'), { recursive: true, encoding: 'utf8' })
    .filter(file => file.endsWith('.svelte') && readFileSync(join(root, 'src', file), 'utf8').includes('<style'))
    .map(file => 'src/' + file.replaceAll('\\', '/')).sort()
  return ({ filename, hash, css }) => {
    const index = filename ? components.indexOf(filename) : -1
    return index < 0 ? `svelte-${hash(filename ?? css)}` : `_${letters[Math.floor(index / 52) - 1] ?? ''}${letters[index % 52]}`
  }
}

export default defineConfig(({ mode, command }) => {
  const env = loadEnv(mode, root, 'VITE_')
  const version = buildVersion(env)
  const controls = env.VITE_PANEL_CONTROLS === '1'
  return {
    // Relative asset URLs: the build carries no origin or mount path.
    base: './',
    define: { __PANEL_VERSION__: JSON.stringify(version) },
    // The icon sprite goes first: the Svelte compiler takes the icon component it builds.
    plugins: [
      iconSprite(),
      cssNames(join(root, 'src')),
      svelte({ compilerOptions: command === 'build' ? { cssHash: componentScope() } : {} }),
      svelteRuntime(svelteVersion, env.VITE_PANEL_SVELTE_PROOF === '1'),
      browserRuntime(),
      versionFile(version, controls),
      sharedNames(),
      withoutExportHelper(),
      viewNeeds(),
    ],
    build: {
      target: 'chrome134',
      manifest: true,
      // Use Terser's compression alongside Rolldown's Oxc minifier.
      minify: 'terser',
      terserOptions: { ecma: 2022, compress: { passes: 3 }, mangle: false, maxWorkers: 1 },
      rolldownOptions: {
        output: {
          minify: { compress: true, mangle: { reserved: exportNames }, codegen: true },
          // Imports and the lists of `viewNeeds` repeat these URLs across the lazy
          // views. Keep the content hash and use the manifest for source names.
          // The server only knows names that end in a hash of eight characters (`_ASSET` in serve.py).
          chunkFileNames: 'assets/c-[hash].js',
          assetFileNames: ({ names: [name = ''] }) => name.endsWith('.css') && name !== 'index.css' ? 'assets/c-[hash].css' : 'assets/[name]-[hash][extname]',
        },
      },
      // Every chrome134 browser supports modulepreload natively, so the polyfill
      // is dead code there. src/shell/load-view.ts asks for the files of lazy views.
      modulePreload: { polyfill: false },
    },
  }
})
