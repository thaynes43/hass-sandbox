import { createHash } from 'node:crypto'
import { readdirSync, readFileSync } from 'node:fs'
import { join, relative } from 'node:path'
import { fileURLToPath } from 'node:url'
import { svelte } from '@sveltejs/vite-plugin-svelte'
import { defineConfig, loadEnv, type Plugin } from 'vite'
import { iconSprite } from './icon-sprite.ts'

const root = fileURLToPath(new URL('.', import.meta.url))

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
function versionFile(version: string): Plugin {
  return {
    name: 'panel-version-file',
    apply: 'build',
    generateBundle() {
      this.emitFile({ type: 'asset', fileName: 'version.json', source: `${JSON.stringify({ version })}\n` })
    },
  }
}

export default defineConfig(({ mode }) => {
  const version = buildVersion(loadEnv(mode, root, 'VITE_'))
  return {
    // Relative asset URLs: the build carries no origin or mount path.
    base: './',
    define: { __PANEL_VERSION__: JSON.stringify(version) },
    // The icon sprite goes first: the Svelte compiler takes the icon component it builds.
    plugins: [iconSprite(), svelte(), versionFile(version)],
    build: {
      target: 'chrome134',
      // Every chrome134 browser supports modulepreload natively, so the polyfill
      // is dead code there. The preload helper, and its `vite:preloadError`
      // event for lazy views, stay.
      modulePreload: { polyfill: false },
    },
  }
})
