<script lang="ts">
  import Icon from '../shell/Icon.svelte'
  import { failingFor, type Entry } from '../core/view-model.ts'

  let { entries, now }: { entries: readonly Entry[]; now: number } = $props()

  // A short display keeps every fault and dependency, five checks, and the number it leaves out.
  const rest = $derived(entries.filter((entry) => entry.kind === 'checker').slice(5).filter(({ state }) => !state || state === 'ok'))
</script>

<span class="checkers" data-testid="health-glance">
  {#each ['dependency', 'checker'] as kind (kind)}
    <span class="{kind}">
      {#each entries.filter((entry) => entry.kind === kind) as entry (entry.key)}
        {@const state = entry.state ?? 'unknown'}
        {@const icon = (entry.healthReport as { icon?: string } | undefined)?.icon}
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
