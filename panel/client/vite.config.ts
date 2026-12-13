import { createHash } from 'node:crypto'
import { readFileSync } from 'node:fs'
import { svelte } from '@sveltejs/vite-plugin-svelte'
import { defineConfig, type Plugin } from 'vite'

/**
 * Emits `version.json` beside the index. The value is the Panel release plus a
 * digest of the built files, so it changes exactly when the served client does.
 * The running client polls it and reloads when idle.
 */
function versionFile(): Plugin {
  return {
    name: 'panel-version-file',
    apply: 'build',
    generateBundle(_options, bundle) {
      const digest = createHash('sha256')
      for (const name of Object.keys(bundle).sort()) {
        const file = bundle[name]
        digest.update(name)
        digest.update(file.type === 'chunk' ? file.code : file.source)
      }
      const release = readFileSync(new URL('../VERSION', import.meta.url), 'utf8').trim()
      const version = `${release}+${digest.digest('hex').slice(0, 12)}`
      this.emitFile({ type: 'asset', fileName: 'version.json', source: `${JSON.stringify({ version })}\n` })
    },
  }
}

export default defineConfig({
  // Relative asset URLs: the build carries no origin or mount path.
  base: './',
  plugins: [svelte(), versionFile()],
  build: { target: 'chrome134' },
})
