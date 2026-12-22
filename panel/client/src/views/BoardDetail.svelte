<script lang="ts">
  import { boardDetail, boardTime } from '../core/board-detail.ts'
  import BoardFrame from './BoardFrame.svelte'

  let { frame, raw, now, offline, more }: {
    frame?: string; raw: unknown; now: number; offline: boolean; more: () => void
  } = $props()
  const report = $derived(boardDetail(raw))
  const scheduled = $derived(report.scheduled?.filter(event => event.at > now))
  let expanded = $state(true)
</script>

<div class="board-panel" data-testid="board-detail">
  <section class="card stack preview">
    <div class="row">
      <h2 class="grow">{offline ? 'Last reported frame' : 'Controller preview'}</h2>
      <button type="button" class="chip tint" data-testid="board-info" onclick={more}>More info</button>
    </div>
    {#if frame}
      <BoardFrame {frame} />
    {:else}
      <p class="grow muted">No frame available</p>
    {/if}
    <div class="line">
      <div><p class="muted">Source</p><h2>{report.source ?? 'Unavailable'}</h2></div>
      <div data-testid="board-ttl">
        <p class="muted">TTL</p>
        <p>{boardTime(report.expires, now, offline) || 'No expiry reported'}</p>
      </div>
    </div>
    {#if report.sleep}<p class="warn">{report.sleep}</p>{/if}
  </section>
  <section class="card stack">
    <button type="button" class="chip tint" data-testid="board-queue" aria-expanded={expanded}
      disabled={!report.sequence?.length && !scheduled?.length}
      onclick={() => expanded = !expanded}>
      Queue status {report.sequence && scheduled ? '· ' + (report.sequence.length + scheduled.length) : ''}
      <span class="grow"></span>{expanded ? 'Collapse' : 'Expand'}
    </button>
    <!-- svelte-ignore a11y_no_noninteractive_tabindex -->
    <div class="scroll" tabindex="0" role="region" aria-label="Upcoming frames" data-testid="board-schedule">
      {#each [report.sequence, scheduled] as rows, lane (lane)}
        <h2>{lane ? 'Upcoming automations' : 'Up next'}</h2>
        {#each (expanded ? rows : []) ?? [] as slot, index (index)}
          <div class="unit">
            <div class="grow">
              <p>{slot.source}</p>
              <p class="muted">{slot.zone ? (index + 1) + ' · ' + slot.zone + ' · ' : ''}{boardTime(slot.at, now, offline, !!slot.zone)}</p>
            </div>
          </div>
        {:else}
          <p class="muted">{rows?.[0]?.source ?? (!rows ? 'Unavailable' : lane ? 'Nothing scheduled' : 'Nothing queued')}</p>
        {/each}
      {/each}
    </div>
  </section>
</div>

<style>
  .board-panel {
    flex: 1;
    display: grid;
    grid-template: minmax(0, 1fr) / minmax(0, 1.45fr) minmax(370px, 1fr);
    gap: var(--gap);
    min-height: 0;
  }
  .preview :global(.vb) { container-type: size; flex: 1; min-height: 0; }
  .chip { min-height: 52px; }
  .line > div:last-child { text-align: right; }
  .muted { font: var(--detail); }
  .warn { border-radius: var(--control); padding: 8px 14px; }
  .scroll h2 { margin: 8px 0; color: var(--primary); }
  @media (max-height: 800px) {
    .card { padding: 12px; gap: 8px; }
    h2, .line { font: var(--label); }
  }
  @media (max-width: 860px) {
    .board-panel { grid-template: 420px 380px / 1fr; overflow-y: auto; }
  }
</style>
