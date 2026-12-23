<script lang="ts">
  import { climateGlance } from '../core/climate-glance.ts'
  import type { Entry } from '../core/view-model.ts'

  let { entry }: { entry: Entry } = $props()
  const glance = $derived(climateGlance(entry))
</script>

<span class="floor" data-testid="entry-{entry.key}" data-tone={glance.tone}>
  <span class="name ell" title={entry.label}>{glance.label}</span>
  <span class="mode ell" data-mode={entry.state} data-testid="climate-mode-{entry.key}"><span class="told">Mode: </span>{glance.mode}</span>
  <span class="current" data-testid="climate-current-{entry.key}">
    <span class="told">Current: {glance.current === null ? 'Not reported' : ''}</span>
    <strong>{glance.current ?? '—'}</strong><small>{glance.current !== null ? glance.unit : ''}</small>
  </span>
  <span class="target" data-testid="climate-target-{entry.key}"><span class="told">Target: {glance.target === null ? 'Not reported' : ''}</span><svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="8" /><circle cx="12" cy="12" r="3" /><path d="M12 2v3m0 14v3M2 12h3m14 0h3" /></svg> {glance.target ?? '—'}</span>
</span>

<style>
  .floor { display: grid; grid-template-columns: minmax(0, 1fr) auto auto auto; align-items: center; gap: 7px; min-width: 0; min-height: 0; flex: none; padding: 2px 0; line-height: 1; border-top: 1px solid var(--line); }
  .name { min-width: 0; font-size: 0.9em; font-weight: 500; }
  .mode { max-width: 6em; padding: 2px 5px; border-radius: 6px; font-size: max(10px, 0.65em); color: var(--primary); background: var(--selected); }
  .mode[data-mode='off'], [data-tone='na'] .mode { color: var(--muted); background: var(--surface); }
  .current { white-space: nowrap; font-variant-numeric: tabular-nums; }
  .current strong { font-size: 1.18em; font-weight: 500; letter-spacing: -0.03em; }
  .current small { font-size: 0.68em; color: var(--muted); margin-left: 1px; }
  .target { font-size: max(10px, 0.72em); color: var(--muted); white-space: nowrap; }
  .target svg { width: 12px; height: 12px; vertical-align: -2px; }
  [data-tone='na'] .current { color: var(--muted); }
  .told { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); white-space: nowrap; }
  @media (max-height: 850px) {
    .floor { padding-block: 1px; gap: 4px; }
    .current strong { font-size: 1.08em; }
  }
</style>
