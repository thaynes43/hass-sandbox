import { createHash } from 'node:crypto'
import { readdirSync, readFileSync } from 'node:fs'
import { join, relative } from 'node:path'
import { fileURLToPath } from 'node:url'
import { svelte } from '@sveltejs/vite-plugin-svelte'
import { type CompileOptions, VERSION as svelteVersion } from 'svelte/compiler'
import ts from 'typescript'
import { defineConfig, loadEnv, type Plugin } from 'vite'
import { iconSprite } from './icon-sprite.ts'

const root = fileURLToPath(new URL('.', import.meta.url))
const deepStateFlag = '__PANEL_SVELTE_DEEP_STATE__'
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
  const files = ['icon-sprite.ts', 'index.html', 'package-lock.json', 'vite.config.ts']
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

// Compress Home together, then the views that open over it. A file of its own
// for every sheet costs each one a fresh gzip window, an import list and more
// requests on its first tap, so what is used together shares a file. Rolldown keeps
// everything not named here apart: rooms, Diagnostics, Theme and the countdown editor. A module goes to the
// first group that claims it, together with whatever it imports that no group before
// it holds. So the parts that several groups use must stand first.
const views = (names: string) => new RegExp(`/src/views/(${names})[^/]*\\.svelte$`)
// Svelte's index lists these for every page, but only a field one can type in or pick
// from uses them, and Home has none. The tag already covers all that Home imports, so
// its group need not follow the imports a second time and bring them back.
const fields = /\/svelte\/src\/internal\/client\/dom\/elements\/bindings\/(input|select)\.js$/
export const chunkGroups = [
  { name: 'panel-initial', priority: 4, tags: ['$initial' as const], test: (id: string) => !fields.test(id), includeDependenciesRecursively: false },
  // The sound of a ring, and nothing else that opens.
  { name: 'chime', priority: 3, test: /\/src\/core\/timer-chime\.ts$/ },
  // Small parts that Theme and Diagnostics share with the sheets. Those must keep working
  // when a sheet cannot load. This stands before every other group with a component: Svelte's
  // index names the form fields too, so the first component would take them along.
  { name: 'common', priority: 3, test: new RegExp(`${fields.source}|/src/(core/theme-choices\\.ts|views/Facts\\.svelte)$`) },
  // What Home loads by itself once a timer runs. It counts as Home. The Timers sheet draws
  // some of the same parts, which are apart so that it does not load the card.
  { name: 'parts', priority: 3, test: /\/src\/(core\/timer-facts\.ts|views\/device-press\.ts)$/ },
  { name: 'timers', priority: 3, test: views('TimerAlarm') },
  // What a press on Home does: it sends and follows the finger. It waits for the first touch.
  { name: 'acts', priority: 3, test: /\/src\/core\/(card-actions|timer-(send|actions)|notice-(share|tile)|music-(home|sheet|volume))\.ts$/ },
  // The styles of all sheets, in one file: apart they are many small ones. A view that a
  // room uses, or that two sheets share, stays out: its styles belong with the sheet file,
  // which a room loads too.
  { name: 'sheet-styles', priority: 3, test: /\/src\/views\/(Access|Board|Calendar|Camera|Climate|Countdown|Health|Lunch|Movie|MusicControls|Notice|NowPlaying|Photo|School|TimerDetail|Weather)\w*\.svelte\?.*type=style/ },
  // The sheet itself, and whatever else two or more views use.
  { name: 'sheet', priority: 2, minShareCount: 2 },
  { name: 'day', priority: 1, test: views('Calendar|School|Lunch') },
  { name: 'status', priority: 1, test: views('(Weather|Climate|Health|Notice|Access|Timer|Countdown)Detail') },
  { name: 'media', priority: 1, test: views('NowPlaying|Movie|Camera|PhotoSettings') },
  { name: 'board', priority: 1, test: views('Board(Detail|Studio)') },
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

/** Specializes the production browser bundle for a mounted SPA that never hydrates server markup. */
function browserRuntime(): Plugin {
  return {
    name: 'panel-browser-runtime',
    apply: 'build',
    enforce: 'post',
    applyToEnvironment: (environment) => environment.config.consumer === 'client',
    config(config) {
      // Keep Vite's single-file IIFE output for the browser test drivers.
      if (config.build?.lib) return
      return { build: { rolldownOptions: { output: { codeSplitting: { groups: chunkGroups } } } } }
    },
    transform(code, id) {
      if (id === '\0vite/preload-helper.js') {
        // Every import() calls this helper. The Panel has a smaller one for the browser it targets.
        if (!code.includes('export const __vitePreload = ')) this.error('Revalidate the Panel view loader after upgrading Vite')
        return `import { loadView } from ${JSON.stringify(join(root, 'src/shell/load-view.ts'))}\nexport const __vitePreload = loadView`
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
    renderChunk(chunk) {
      const code = chunk.includes('__VITE_PRELOAD__') ? failuresOutside(chunk) : chunk
      if (!code.includes(deepStateFlag)) return code === chunk ? undefined : code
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

// Short, deterministic scope classes for the client. Assign in filename
// order so parallel compilation cannot change output or create collisions.
export function componentScope(): NonNullable<CompileOptions['cssHash']> {
  const components = readdirSync(join(root, 'src'), { recursive: true, encoding: 'utf8' })
    .filter(file => file.endsWith('.svelte'))
    .map(file => 'src/' + file.replaceAll('\\', '/')).sort()
  return ({ filename, hash, css }) => {
    const index = filename ? components.indexOf(filename) : -1
    return index < 0 ? `svelte-${hash(filename ?? css)}` : `_s${index.toString(36)}`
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
      svelte({ compilerOptions: command === 'build' ? { cssHash: componentScope() } : {} }),
      browserRuntime(),
      versionFile(version, controls),
    ],
    build: {
      target: 'chrome134',
      manifest: true,
      // Use Terser's compression alongside Rolldown's Oxc minifier.
      minify: 'terser',
      terserOptions: { ecma: 2022, compress: { passes: 3 }, mangle: false, maxWorkers: 1 },
      rolldownOptions: {
        output: {
          minify: true,
          // Imports and the preload table repeat these URLs across the lazy
          // views. Keep the content hash and use the manifest for source names.
          // The browser fault test intercepts Diagnostics by its public name.
          // The server only knows names that end in a hash of eight characters (`_ASSET` in serve.py).
          chunkFileNames: chunk => chunk.name === 'Diagnostics' ? 'assets/[name]-[hash].js' : 'assets/c-[hash].js',
          assetFileNames: ({ names: [name = ''] }) => name.endsWith('.css') && name !== 'index.css' ? 'assets/c-[hash].css' : 'assets/[name]-[hash][extname]',
        },
      },
      // Every chrome134 browser supports modulepreload natively, so the polyfill
      // is dead code there. src/shell/load-view.ts asks for the files of lazy views.
      modulePreload: { polyfill: false },
    },
  }
})
