<script lang="ts">
  import Icon from '../shell/Icon.svelte'
  import { describe, failingFor, hiddenCue, type Entry } from '../core/view-model.ts'

  let { entries, now, fitted }: { entries: readonly Entry[]; now: number; fitted: (cue: string) => void } = $props()

  // A short display keeps every fault and dependency, five checks, and the number it leaves out.
  const rest = $derived(entries.filter((entry) => entry.kind === 'checker').slice(5).filter(({ state }) => !state || state === 'ok'))

  // While the heartbeat is not fresh, the head already says why (Stale or Unknown), and a count of unknowns adds nothing.
  // A fresh one with checks that report nothing yet, as after a restart, still has its hidden unknowns counted.
  const known = $derived(entries.some((entry) => entry.healthHeartbeat && describe(entry, now).tone === 'idle'))
  let list = $state.raw<globalThis.HTMLSpanElement>()
  // Only whole rows show, wherever the card is scrolled: the top of a row cut off by its edge said nothing. The
  // head counts those that need a look among the others, a line that sums up checks counting for all of them.
  $effect(() => {
    const box = list, rows = [...(box?.querySelectorAll<globalThis.HTMLElement>('[data-state], .rest') ?? [])]
    if (!box || !entries) return
    const watch = new globalThis.IntersectionObserver((seen) => {
      for (const { target, intersectionRatio } of seen) (target as globalThis.HTMLElement).style.visibility = intersectionRatio > 0.99 ? '' : 'hidden'
      // The line over the checks goes with their first row.
      const line = box.lastElementChild as globalThis.HTMLElement
      line.style.borderTopColor = (line.firstElementChild as globalThis.HTMLElement | null)?.style.visibility ? 'transparent' : ''
      fitted(known ? hiddenCue(rows.flatMap((row) => row.style.visibility && row.getClientRects().length
        ? row.dataset.state ?? rest.map(({ state }) => state ?? 'unknown') : [])) : '')
    }, { root: box.parentElement, threshold: [0, 0.99] })
    for (const row of rows) watch.observe(row)
    return () => watch.disconnect()
  })
</script>

<span class="checkers" data-testid="health-glance" bind:this={list}>
  {#each ['dependency', 'checker'] as kind (kind)}
    <span class="{kind}">
      {#each entries.filter((entry) => entry.kind === kind) as entry (entry.key)}
        {@const state = entry.state ?? 'unknown'}
        {@const icon = entry.healthReport?.icon}
        <span data-testid="entry-{entry.key}" data-state={state}>
          <span role="img" aria-label={state}>{#if state === 'ok' && icon}<Icon path={icon} />{/if}</span>{entry.label}<span class="failing">{failingFor(entry, now)}</span>
        </span>
      {/each}
      {#if kind === 'checker' && rest.length}
        <span class="rest">+{rest.length} more{rest.every((entry) => entry.state) ? ' OK' : ''}</span>
      {/if}
    </span>
  {/each}
</span>
