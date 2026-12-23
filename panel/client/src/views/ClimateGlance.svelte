<script lang="ts">
  import { climateGlance } from '../core/climate-glance.ts'
  import type { Entry } from '../core/view-model.ts'

  let { entry }: { entry: Entry } = $props()
  const glance = $derived(climateGlance(entry))
</script>

<!-- One floor: its name, then the temperature now and what the thermostat is set to. -->
<span class="floor" data-testid="entry-{entry.key}" data-tone={glance.tone} data-active={glance.active}>
  <span>{glance.label}</span>
  <span class="now">
    <span class="told" data-testid="climate-mode-{entry.key}">Mode: {glance.mode}</span>
    <span class="current" data-testid="climate-current-{entry.key}"><span class="told">Current: {glance.current ? '' : 'Not reported'}</span><span>{glance.current ?? '—'}</span>{#if glance.current}<span class="degrees">{glance.unit}</span>{/if}</span>
    <span class="set" class:pair={glance.target?.includes('–')} data-testid="climate-target-{entry.key}"><span class="told">Target: {glance.target ? '' : 'Not reported'}</span>{#if glance.tone === 'na'}Offline{:else if glance.tone === 'idle'}{glance.mode}{:else if glance.target}{#if !glance.target.includes('–')}<span class="word">set</span>{/if}{glance.target.replace(glance.unit, '')}<span class="degrees">{glance.unit}</span>{:else}—{/if}</span>
  </span>
</span>

<style>
  .floor { container-type: inline-size; }
  .now { display: flex; align-items: baseline; gap: 5px; min-width: 0; }
  .current { font-size: 1.32em; line-height: 1.1; letter-spacing: -0.02em; }
  .degrees { font-weight: 400; }
  .set { overflow: hidden; text-overflow: ellipsis; color: var(--muted); font-size: max(12px, 0.75em); font-weight: 400; }
  .floor[data-active='heating'] .set { color: var(--warm); }
  .floor[data-active='cooling'] .set { color: var(--cool); }
  [data-tone='na'] .current { color: var(--muted); }
  .told { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); }
  .word { margin-right: 0.25em; }
  /* A narrow cell keeps the word, or the two numbers read as two temperatures. One degree sign is enough. */
  @container (width < 116px) {
    .word ~ .degrees { display: none; }
    .now { gap: 3px; margin-right: -0.4em; }
    .current { font-size: 1.2em; }
    .set { letter-spacing: -0.03em; }
  }
  /* A short place has no room for a range on one line, half degrees least of all. It breaks after the dash, and
     the cell beside it keeps its name and its temperature on the same lines. */
  :global(.brief) .pair { width: min-content; white-space: normal; line-height: 1; }
  :global(.brief > .cells:has(.pair)) .now { display: grid; grid-template-columns: auto 1fr; align-content: center; min-height: max(24px, 1.5em); }
  :global(.brief) .now:has(.pair) { align-items: center; }
  /* Half a column has room for one temperature. */
  @container (width < 5.2em) { .set { display: none; } }
</style>
