<script lang="ts">
  import { accessView } from '../core/access-view.ts'
  import type { Entry } from '../core/view-model.ts'

  // Read-only: the status of each lock, garage door and door sensor, and every other entry as reported.
  let { entries, now, group }: { entries: readonly Entry[]; now: number; group: 'garage' | 'locks' } = $props()

  const access = $derived(accessView(entries, now))
</script>

<div class="sheets" class:single={entries.length < 2} data-testid="access-detail" data-group={group}>
  {#if access.counts.length > 0}
    <p class="row empty" data-testid="access-summary">
      {#each access.counts as count (count.status)}
        <span class={count.flag ? `tag ${count.flag}` : 'title'} data-status={count.status}>{count.text}</span>
      {/each}
    </p>
  {/if}
  {#each access.tiles as tile (tile.entry.key)}
    <article
      class="card fact {tile.flag}"
      data-testid="detail-{tile.entry.key}"
      data-tone={tile.tone}
      data-status={tile.status}
    >
      <h2>{tile.entry.label}</h2>
      <p class={tile.note ? 'full' : 'big'}>{tile.value}</p>
      {#each tile.lines as line (line)}
        <p class:muted={!tile.flag}>{line}</p>
      {/each}
      <dl class="facts">
        {#each tile.rows as [name, value] (name)}
          <dt class:muted={!tile.flag}>{name}</dt>
          <dd>{value}</dd>
        {/each}
      </dl>
    </article>
  {:else}
    <p class="card muted">This is no longer reported.</p>
  {/each}
</div>
