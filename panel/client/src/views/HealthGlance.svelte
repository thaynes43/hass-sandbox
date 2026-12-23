<script lang="ts">
  import { elapsed, type Entry } from '../core/view-model.ts'

  let { entries, now }: { entries: readonly Entry[]; now: number } = $props()

  // A short display keeps every fault and dependency, five checks, and the number it leaves out.
  const FEW = 5
  const quiet = (entry: Entry) => entry.state === null || entry.state === 'ok'
  const rest = $derived(entries.filter((entry) => entry.kind === 'checker').slice(FEW).filter(quiet))

  /** How long the oldest failing result has failed, from the gateway's time in epoch seconds. */
  function failing(entry: Entry): string {
    const since = Number((entry.healthReport as { since?: unknown } | undefined)?.since)
    return since > 0 && !quiet(entry) ? elapsed(now - since * 1000) : ''
  }
</script>

<span class="checkers" data-testid="health-glance">
  {#each ['dependency', 'checker'] as kind (kind)}
    <span class={kind}>
      {#each entries.filter((entry) => entry.kind === kind) as entry (entry.key)}
        {@const state = entry.state ?? 'unknown'}
        {@const time = failing(entry)}
        <span data-testid="entry-{entry.key}" data-state={state}>
          <span role="img" aria-label={state}></span>{entry.label}{#if time}<span class="failing">{time}</span>{/if}
        </span>
      {/each}
      {#if kind === 'checker' && rest.length}
        <span class="rest">+{rest.length} more{rest.every((entry) => entry.state) ? ' OK' : ''}</span>
      {/if}
    </span>
  {/each}
</span>
