<script lang="ts">
  import { climateGlance } from '../core/climate-glance.ts'
  import type { Entry } from '../core/view-model.ts'

  let { entry }: { entry: Entry } = $props()
  const glance = $derived(climateGlance(entry))
  // Half degrees in a range, or a hundred and more: the line needs all the width there is.
  const long = $derived((glance.target ?? '').length > 7 || (glance.current ?? '').length > 4)
</script>

<!-- One floor: its name, then the temperature now and what the thermostat is set to. -->
<span class="floor" data-testid="entry-{entry.key}" data-tone={glance.tone} data-active={glance.active}>
  <span>{glance.label}</span>
  <span class="now" class:long>
    <span class="told" data-testid="climate-mode-{entry.key}">Mode: {glance.mode}</span>
    <span class="current" data-testid="climate-current-{entry.key}"><span class="told">Current: {glance.current ? '' : 'Not reported'}</span><span>{glance.current ?? '—'}</span>{#if glance.current}<span class="degrees">{glance.unit}</span>{/if}</span>
    <span class="set" data-testid="climate-target-{entry.key}"><span class="told">Target: {glance.target ? '' : 'Not reported'}</span>{#if glance.tone === 'na'}Offline{:else if glance.tone === 'idle'}{glance.mode}{:else if glance.target}{#if !glance.target.includes('–')}<span class="word">set</span>{/if}{glance.target.replace(glance.unit, '')}<span class="degrees">{glance.unit}</span>{:else}—{/if}</span>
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
  .long { gap: 3px; margin-right: -0.4em; }
  /* As high as the others, so that both cells keep their lines. */
  .long .current { font-size: 1.2em; line-height: 1.21; }
  /* A narrow cell keeps the word, or the two numbers read as two temperatures. One degree sign is enough. */
  @container (width < 116px) {
    .word ~ .degrees, .long .set .degrees { display: none; }
    .now { gap: 3px; margin-right: -0.4em; }
    .current { font-size: 1.2em; }
    .set { letter-spacing: -0.03em; }
    .long .current { font-size: 1em; line-height: 1.32; }
    .long .set { letter-spacing: -0.05em; }
  }
  /* Half a column has room for one temperature. */
  @container (width < 5.2em) { .set { display: none; } }
</style>
