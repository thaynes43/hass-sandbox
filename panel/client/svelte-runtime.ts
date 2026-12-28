import type { Plugin } from 'vite'

/**
 * What this build leaves out of Svelte.
 *
 * Svelte's runtime carries code for features that the panel does not use: async components with
 * forks and pending boundaries, abort signals, `$state.eager`, `$inspect`, transitions and custom
 * renderers. That code hangs on a few values which never change without those features, but the
 * bundler cannot know that. The lists below name the values, and the build writes them where
 * Svelte reads them, so the bundler drops what can no longer run. No rule of Svelte is changed.
 *
 * Three checks keep this true:
 * - The build stops when a component starts to use such a feature (`DOORS`).
 * - The build stops with any other version of Svelte than the one these lists were read from.
 * - A proof build (`VITE_PANEL_SVELTE_PROOF=1`) keeps all of Svelte's code and compares every value
 *   while the page runs. A wrong one replaces the page with its name, so no browser suite can pass.
 *
 * To take a new version of Svelte: read each place below in its source again, run the browser
 * suites on proof builds, and only then write the version here.
 */
export const REVIEWED = '5.61.0'

const batch = 'client/reactivity/batch.js'
const boundary = 'client/dom/blocks/boundary.js'
const each = 'client/dom/blocks/each.js'
const effects = 'client/reactivity/effects.js'
const events = 'client/dom/elements/events.js'
const render = 'client/render.js'
const select = 'client/dom/elements/bindings/select.js'
const style = 'client/dom/elements/style.js'

/**
 * The functions that switch on a feature left out here, by the file that declares them. The build
 * empties them. For an abort signal and `$state.eager` that alone lets the bundler drop the rest.
 */
export const DOORS: Record<string, string[]> = {
  'flags/index.js': ['enable_async_mode_flag', 'enable_custom_renderers_flag'],
  'client/dom/blocks/await.js': ['await_block'],
  'client/dom/elements/transitions.js': ['animation', 'transition'],
  'client/reactivity/deriveds.js': ['async_derived'],
  [batch]: ['eager', 'fork'],
  [effects]: ['async_effect', 'eager_effect'],
  'client/runtime.js': ['get_abort_signal', 'settled'],
  [render]: ['unmount'],
  [select]: ['set_default_select_value'],
}

/** Variables that keep their first value: whatever writes another one stands behind a door. */
export const FIXED: [file: string, name: string, value: string][] = [
  // Only a batch in async mode, or a fork, sees other values than the latest.
  [batch, 'batch_values', 'null'],
  [batch, 'view_cache', 'null'],
  ['client/custom-renderer/state.js', 'current_renderer', 'null'],
]

/** Expressions that always give the same. Every place with the text counts. */
export const FACTS: [file: string, code: string | RegExp, value: string][] = [
  // Only `fork` sets it.
  [batch, /(?<![\w$.])(?:this|batch|later)\.is_fork(?! =)/g, 'false'],
  ['client/runtime.js', /(?<![\w$.])(?:batch|other|target)\.is_fork/g, 'false'],
  // Without async mode this method answers on its first line.
  [batch, 'this.#is_deferred()', 'false'],
  // Only async work is counted and waited for, and only an abort signal asks batches to merge.
  [batch, 'this.#decremented.length > 0', 'false'],
  [batch, 'batch.#decremented.length > 0', 'false'],
  [batch, 'batch.#pending.size > 0', 'false'],
  [batch, 'this.#pending.size === 0', 'true'],
  [batch, 'this.merge_requests.size > 0', 'false'],
  [batch, '(reaction.f & ASYNC) !== 0', 'false'],
  // A boundary waits only in async mode, and only with a `pending` snippet.
  [batch, '!defer_if_pending(effect)', 'true'],
  [boundary, /(?<=if \()this\.#pending_effect(?=\) \{)/g, 'false'],
  // No element has a transition, so every outro ends at once.
  [effects, 'effect.nodes && effect.nodes.t', 'null'],
  [effects, 'remaining > 0', 'false'],
  [each, '(flags & EACH_IS_ANIMATED) !== 0', 'false'],
  [each, 'done.length === length', 'true'],
  [each, /(?<=if \()group(?=\) \{)/g, 'false'],
  [each, 'state.outrogroups !== null', 'false'],
  // No element has a `style:` directive beside a `style` attribute or a spread. The build looks for one (`mixed`).
  ['shared/attributes.js', /(?<=if \()value(?=\) \{\n\t+\/\/ strip comments)/g, 'false'],
  // And none is `|important`, which would come as a list. The build looks for one (`important`).
  ['shared/attributes.js', 'Array.isArray(styles)', 'false'],
  [style, 'Array.isArray(next_styles)', 'false'],
  // No `<select>` takes several values. The build looks for one (`several`).
  [select, 'select.multiple', 'false'],
  // Only `defaultValue` on a `<select>` sets it.
  [select, "'__defaultValue' in select", 'false'],
]

/** Methods that nothing calls once the above is settled. The build looks for calls that are left. */
export const UNCALLED: Record<string, string[]> = {
  [batch]: ['is_blocked_by', 'is_boundary_ready', 'commit_writes', 'increment', 'decrement', 'settled'],
  [boundary]: ['is_ready', 'reveal', 'queue_effects', 'update_effect_pending', 'defer_effect'],
}

/**
 * What stands ready for `unmount` alone. The page is mounted once and stays, so nothing ever asks for it.
 * A library build keeps this and `unmount`: only tests make one, and they put up many views in turn.
 */
export const FOR_UNMOUNT: [file: string, code: RegExp][] = [
  [render, /\n\tmounted_components\.set\(component, unmount\);/],
  [render, /\n\t\treturn \(\) => \{\n\t\t\tstop_listening\?\.\(\);\n.*?\n\t\t\};(?=\n\t\}\);\n)/s],
  [events, /\n\n\treturn \(\) => \{\n\t\tfor \(var event_name of registered_events\) \{\n.*?\n\t\};(?=\n\}\n)/s],
  [effects, /(?<=\nexport function component_root\(fn\) \{\n\tBatch\.ensure\(\);\n\t)const effect = (create_effect\([^\n]*)\n\n\treturn .*?\n\t\};(?=\n\}\n)/s],
]

const files = new Set([...FACTS, ...FIXED, ...FOR_UNMOUNT].map(([file]) => file).concat(Object.keys(UNCALLED), Object.keys(DOORS)))
const doorMark = '__PANEL_SVELTE_DOOR__'
/** Any way to reach such a method by its name: `.x`, `?.x` or `['x']`. */
export const uncalled = new RegExp(`(?:\\.|\\[["'\`])(${Object.values(UNCALLED).flat().join('|')})(?![\\w$])`)
/**
 * What the compiler writes for a `style:` directive beside a `style` attribute or a spread. A `;` in the attribute
 * hides it from this pattern. `tests/svelte-runtime.test.ts` reads the markup of every view, so it finds that too.
 */
const mixed = /\[\$\.STYLE\]|\bset_style\([\w$]+, (?!'', )[^;]+, (?:\{\}|styles\w*), \{/
/** What it writes for `style:…|important`, and a `<select>` for several values in a view's markup or script. A `>` or a word inside quotes is no part of the tag. */
const important = /\bset_style\([^;]*, \[\{/
const several = /<select\b(?:"[^"]*"|[^">])*\smultiple\b|\.multiple = /
/** The text itself, and never the end or the start of a longer name. */
const literal = (text: string) => `${/^\w/.test(text) ? '(?<![\\w$.#])' : ''}${text.replace(/[\\^$.*+?()[\]{}|]/g, '\\$&')}(?![\\w$])`

/** One file of Svelte's runtime with the lists written into it. For a proof it gets checks of them instead. `page` is false for a library build. */
export function trimmed(file: string, code: string, proof = false, page = true): string {
  const edit = (pattern: RegExp, text: (found: string) => string) => {
    if (code.search(pattern) < 0) throw new Error(`Svelte's ${file} no longer has ${pattern.source}. See svelte-runtime.ts.`)
    code = code.replace(pattern, text)
  }
  const label = (text: string) => JSON.stringify(`${file}: ${text}`)

  for (const [where, text, value] of FACTS) {
    if (where !== file) continue
    edit(typeof text === 'string' ? new RegExp(literal(text), 'g') : text, (found) =>
      proof ? `$$same(${label(found)}, ${value}, ${value === 'null' ? '' : '!!'}(${found}))` : value)
  }
  for (const [where, name, value] of FIXED) {
    if (where !== file) continue
    const write = new RegExp(`(?<!(?:let|const) )(?<![\\w$.#])${name} = `, 'g')
    if (proof) {
      edit(write, (found) => `$$written[${label(name)}] = ${found}`)
      code += `\n$$keep(${label(name)}, ${value});\n`
    } else {
      edit(new RegExp(`\\blet ${name} = ${value};`), () => `const ${name} = ${value};`)
      edit(write, () => '')
    }
  }
  for (const method of proof ? [] : UNCALLED[file] ?? []) {
    edit(new RegExp(`\\n\\t${method}\\([^\\n]*\\{\\n.*?\\n\\t\\}(?=\\n)`, 's'), () => '')
  }
  for (const [where, text] of page && !proof ? FOR_UNMOUNT : []) {
    if (where === file) edit(text, (found) => /create_effect\([^\n]*/.exec(found)?.[0] ?? '')
  }
  for (const name of DOORS[file] ?? []) {
    if (name === 'unmount' && !page) continue
    edit(new RegExp(`(?<=\\nexport (?:async )?function ${name}\\([^\\n]*\\) \\{)\\n.*?(?=\\n\\}\\n)`, 's'), (body) => ` ${doorMark}(${JSON.stringify(name)});${proof ? body : ''}`)
  }
  return proof && /\$\$(?:same|keep)\(/.test(code) ? `import { $$same, $$keep, $$written } from ${JSON.stringify(proofId)};\n${code}` : code
}

const proofId = '\0panel-svelte-proof'
export const proofCode = `
/** How often each value was compared, for whoever wants to know what a suite has covered. */
export const seen = globalThis.__PANEL_SVELTE_PROOF__ = new Map()
export const $$written = {}
export function $$same(name, fact, value) {
  seen.set(name, (seen.get(name) ?? 0) + 1)
  if (value === fact) return value
  document.documentElement.textContent = 'Not true of Svelte: ' + name
  throw new Error('Not true of Svelte: ' + name)
}
export function $$keep(name, fact) {
  Object.defineProperty($$written, name, { set: (value) => { $$same(name, fact, value) } })
}
`

export function svelteRuntime(version: string, proof: boolean): Plugin {
  let page = true
  return {
    name: 'panel-svelte-runtime',
    apply: 'build',
    enforce: 'post',
    applyToEnvironment: (environment) => environment.config.consumer === 'client',
    configResolved: ({ build }) => { page = !build.lib },
    buildStart() {
      if (version !== REVIEWED) this.error(`svelte-runtime.ts was read from Svelte ${REVIEWED}, and this is ${version}. Its first comment says what to do.`)
    },
    resolveId: (id) => id === proofId ? id : undefined,
    load: (id) => id === proofId ? proofCode : undefined,
    transform(code, id) {
      const file = id.split('/node_modules/svelte/src/internal/')[1]
      if (file && files.has(file)) return trimmed(file, code, proof, page)
      if (id.endsWith('.svelte') && mixed.test(code)) this.error(`${id} has style: beside style="…" or a spread, and svelte-runtime.ts leaves that out. Use one of them for all`)
      if (id.endsWith('.svelte') && important.test(code)) this.error(`${id} has style:…|important, and svelte-runtime.ts leaves that out. Write a rule in its styles`)
      if (id.endsWith('.svelte') && several.test(code)) this.error(`${id} has a <select multiple>, and svelte-runtime.ts leaves that out`)
    },
    generateBundle(_, bundle) {
      for (const chunk of Object.values(bundle)) {
        if (chunk.type !== 'chunk') continue
        const opened = new RegExp(`${doorMark}\\W+(\\w+)`).exec(chunk.code)?.[1]
        if (opened) this.error(`${chunk.fileName} needs Svelte's ${opened}, which svelte-runtime.ts leaves out`)
        const called = !proof && uncalled.exec(chunk.code)?.[1]
        if (called) this.error(`${chunk.fileName} still asks for ${called}, which svelte-runtime.ts leaves out`)
      }
    },
  }
}
