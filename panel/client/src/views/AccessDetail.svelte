<script lang="ts">
  import type { Snippet } from 'svelte'
  import Facts from './Facts.svelte'
  import { accessView } from '../core/access-view.ts'
  import type { Entry } from '../core/view-model.ts'

  // Read-only: the status of each lock, garage door and door sensor, and every other entry as reported.
  let { entries, now, group, adjustments }: { entries: readonly Entry[]; now: number; group: 'garage' | 'locks'; adjustments?: Snippet<[Entry]> } = $props()

  const access = $derived(accessView(entries, now))
</script>

<div class="sheets access-sheets" class:single={entries.length < 2} data-testid="access-detail" data-group={group}>
  {#if access.counts.length > 0}
    <p class="row empty" data-testid="access-summary">
      {#each access.counts as count (count.status)}
        <span class={count.flag ? `tag ${count.flag}` : 'title'} data-status={count.status}>{count.text}</span>
      {/each}
    </p>
  {/if}
  {#each access.tiles as tile (tile.entry.key)}
    {@const lock = tile.entry.kind === 'lock' || (tile.entry.kind === 'binary_sensor' && tile.entry.attributes.device_class === 'lock')}
    {@const garage = (tile.entry.kind === 'cover' && tile.entry.attributes.device_class === 'garage') || (tile.entry.kind === 'binary_sensor' && tile.entry.attributes.device_class === 'garage_door')}
    <article
      class="card fact access-card {tile.flag}"
      data-testid="detail-{tile.entry.key}"
      data-tone={tile.tone}
      data-status={tile.status}
    >
      <div class="access-heading">
        <span class="access-symbol" aria-hidden="true">
          <svg viewBox="0 0 40 40" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
            {#if tile.status === 'unavailable' || tile.status === 'unknown'}
              <circle cx="20" cy="20" r="13" />
              {#if tile.status === 'unavailable'}
                <path d="m11 29 18-18" />
              {:else}
                <path d="M16 15a4 4 0 0 1 8 0c0 3-4 3-4 6m0 5h.01" />
              {/if}
            {:else if tile.status === 'jammed'}
              <path d="m20 6 15 27H5L20 6Zm0 9v8m0 5h.01" />
            {:else if tile.status === 'moving' && lock}
              <path d="M10 14a11 11 0 0 1 19-3l3 4m0-8v8h-8M30 26a11 11 0 0 1-19 3l-3-4m0 8v-8h8" />
            {:else if lock}
              <rect x="10" y="18" width="20" height="16" rx="3" />
              {#if tile.status === 'locked'}
                <path d="M14 18v-6a6 6 0 0 1 12 0v6" />
              {:else}
                <path d="M14 18v-6a6 6 0 0 1 12 0" />
              {/if}
              <path d="M20 25v3" />
            {:else if garage}
              <path d="M4 34V15L20 6l16 9v19M9 34V17h22v17" />
              {#if tile.status === 'closed'}
                <path d="M9 23h22M9 28h22M9 34h22" />
              {:else if tile.status === 'moving'}
                <path d="M9 23h22m-11 4v8" />
                <path d={tile.entry.state === 'opening' ? 'm17 30 3-3 3 3' : 'm17 32 3 3 3-3'} />
              {:else}
                <path d="M9 20h22M5 34h30" />
              {/if}
            {:else if tile.status !== null}
              <path d="M7 34h26M10 34V7h20v27" />
              {#if tile.status === 'closed'}
                <path d="M13 10h14v24H13V10Zm10 12h.01" />
              {:else}
                <path d="m13 10 11 4v21l-11-4V10Zm7 12h.01" />
              {/if}
            {:else}
              <path d="M10 8h20v26H10V8Zm5 8h10m-10 6h10m-10 6h6" />
            {/if}
          </svg>
        </span>
        <h2>{tile.entry.label}</h2>
      </div>
      {#if tile.note}<p class="muted">Reported note</p>{/if}
      <p class={tile.note ? 'full' : 'big'}>{tile.value}</p>
      {#each tile.lines as line (line)}
        <p class:muted={!tile.flag}>{line}</p>
      {/each}
      <Facts rows={tile.rows} muted={!tile.flag} />
      {@render adjustments?.(tile.entry)}
    </article>
  {:else}
    <p class="card muted">This is no longer reported.</p>
  {/each}
</div>

<style>
  .access-sheets { grid-template-columns: repeat(auto-fit, minmax(min(100%, 280px), 1fr)); }
  .access-sheets.single { grid-template-columns: minmax(0, 920px); }
  .access-sheets > .empty { flex-wrap: wrap; }
  .access-card {
    --access-accent: var(--muted);
    padding: clamp(18px, 2vw, 28px);
    background: var(--surface);
    color: var(--ink);
    box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--line) 45%, transparent);
  }
  .access-card.warn { --access-accent: var(--on-attention); }
  .access-card.fail { --access-accent: var(--on-error); }
  .access-heading { display: flex; align-items: center; gap: 14px; min-width: 0; margin-bottom: 10px; }
  .access-heading h2 { min-width: 0; font: var(--title); }
  .access-symbol {
    display: grid;
    place-items: center;
    flex: none;
    width: 64px;
    height: 64px;
    border-radius: min(var(--card), 20px);
    color: var(--access-accent);
    background: color-mix(in srgb, var(--access-accent) 10%, var(--surface));
  }
  .access-symbol svg { width: 44px; height: 44px; }
  .access-card > .big { font-size: clamp(32px, 3.5vw, 48px); line-height: 1.15; color: var(--access-accent); }
</style>
