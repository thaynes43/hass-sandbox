<script lang="ts">
  import { elapsed, type Entry } from '../core/view-model.ts'

  let { entries, now }: { entries: readonly Entry[]; now: number } = $props()

  // A short display keeps every fault and dependency, five checks, and the number it leaves out.
  const rest = $derived(entries.filter((entry) => entry.kind === 'checker').slice(5).filter(({ state }) => !state || state === 'ok'))
</script>

<span class="checkers" data-testid="health-glance">
  {#each ['dependency', 'checker'] as kind (kind)}
    <span class="{kind}">
      {#each entries.filter((entry) => entry.kind === kind) as entry (entry.key)}
        {@const state = entry.state ?? 'unknown'}
        <!-- When its oldest failing result began, in epoch seconds. The gateway sends it with a failing check only. -->
        {@const since = (entry.healthReport as { since?: number } | undefined)?.since}
        <span data-testid="entry-{entry.key}" data-state={state}>
          <span role="img" aria-label={state}></span>{entry.label}<span class="failing">{since ? elapsed(now - since * 1000) : ''}</span>
        </span>
      {/each}
      {#if kind === 'checker' && rest.length}
        <span class="rest">+{rest.length} more{rest.every((entry) => entry.state) ? ' OK' : ''}</span>
      {/if}
    </span>
  {/each}
</span>
