import { readFileSync } from 'node:fs'

// Apart from the other helpers: those also run in the browser checks, where there is no file to read.
/** Every group that the gateway may send to Home, from its own source. */
export const HOME_GROUP_IDS = [.../^HOME_GROUPS = frozenset\(\s*\{([^}]*)\}/m
  .exec(readFileSync(new URL('../../gateway/panel_gateway/connected.py', import.meta.url), 'utf8'))![1].matchAll(/"([a-z]+)"/g)].map(([, id]) => id)
