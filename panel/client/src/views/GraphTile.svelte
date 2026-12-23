<script lang="ts">
  import { describe, type Entry } from '../core/view-model.ts'
  import { detail, now } from '../shell/runtime.ts'
  import { deviceIcon } from './device-icons.ts'
  import History from './History.svelte'

  // The original's power card: name and icon, the reading, and the last three hours below.
  let { entry }: { entry: Entry } = $props()
  const icon = $derived(deviceIcon(entry))
  const reading = $derived(describe(entry, $now))
</script>

<button type="button" class="graph" class:na={reading.tone === 'na'} data-testid="entry-{entry.key}" data-tone={reading.tone}
  onclick={() => detail.set({ title: entry.label, key: entry.key })}>
  <span class="name ell">{entry.label}</span>
  <svg viewBox="0 0 24 24" aria-hidden="true" data-device-icon={icon.name}><path class:filled={icon.filled} d={icon.path} /></svg>
  <span class="value">{reading.value}</span>
  <History {entry} hours={3} plain />
</button>

<style>
  .graph {
    display: grid; grid-template: auto auto minmax(0, 1fr) / minmax(0, 1fr) auto; gap: 2px 12px; min-width: 0; margin-block: 4px; padding: 14px 16px 0; overflow: hidden;
    border-radius: min(var(--card), 17px); background: var(--surface); color: var(--ink); text-align: left; touch-action: pan-y;
    box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--line) 22%, transparent);
  }
  .name { color: var(--muted); font: 500 18px/26px var(--font); }
  .value { grid-column: 1 / -1; font: 500 30px/36px var(--font); }
  .na .value { color: var(--muted); font-size: 20px; }
  .graph > svg { width: 26px; height: 26px; color: var(--muted); }
  .filled { fill: currentColor; stroke: none; }
  .graph > :global(figure) { grid-column: 1 / -1; margin: 0 -16px; }
  .graph :global(figcaption) { padding: 0 16px 14px; }
  .graph:focus-visible { outline: 3px solid var(--primary); outline-offset: -3px; }
</style>
