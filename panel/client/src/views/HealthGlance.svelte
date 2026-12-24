<script lang="ts">
  import Icon from '../shell/Icon.svelte'
  import { failingFor, hiddenCue, type Entry } from '../core/view-model.ts'

  let { entries, now, fitted }: { entries: readonly Entry[]; now: number; fitted: (cue: string) => void } = $props()

  // A short display keeps every fault and dependency, five checks, and the number it leaves out.
  const rest = $derived(entries.filter((entry) => entry.kind === 'checker').slice(5).filter(({ state }) => !state || state === 'ok'))

  let list = $state.raw<globalThis.HTMLSpanElement>()
  // Only whole rows show, wherever the card is scrolled: the top of a row cut off by its edge said nothing. The
  // head counts those that need a look among the others, a line that sums up checks counting for all of them.
  $effect(() => {
    const box = list, card = box?.parentElement
    if (!box || !card || !entries.length) return
    const whole = new Map<globalThis.Element, boolean>()
    const watch = new globalThis.IntersectionObserver((seen) => {
      for (const { target, intersectionRatio } of seen) {
        whole.set(target, intersectionRatio > 0.99)
        ;(target as globalThis.HTMLElement).style.visibility = intersectionRatio > 0.99 ? '' : 'hidden'
      }
      // The line over the checks goes with their first row.
      const first = box.querySelector('.checker > [data-state]'), line = first?.parentElement
      if (line) line.style.borderTopColor = whole.get(first) === false ? 'transparent' : ''
      fitted(hiddenCue([...whole].flatMap(([row, shown]) => shown || !row.getClientRects().length ? []
        : row.matches('.rest') ? rest.map(({ state }) => state ?? 'unknown') : [(row as globalThis.HTMLElement).dataset.state ?? 'unknown'])))
    }, { root: card, threshold: [0, 0.99] })
    for (const row of box.querySelectorAll('[data-state], .rest')) watch.observe(row)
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
