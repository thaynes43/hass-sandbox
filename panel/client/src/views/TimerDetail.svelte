<script lang="ts">
  import { timerBoard } from '../core/timer-view.ts'
  import { attributeRows, describe, type Entry } from '../core/view-model.ts'

  // Takes the place of the sheets in the detail area, under its header.
  let { entries, now, countdown }: { entries: readonly Entry[]; now: number; countdown: readonly Entry[] } = $props()

  const board = $derived(timerBoard(entries, now))
</script>

<div class="board" data-testid="timer-detail" data-slots={board.slots.length}>
  {#if board.slots.length > 0}
    <div class="slots">
      {#each board.slots as slot (slot.slot)}
        <section class="card slot" data-timer={slot.slot} data-status={slot.status}>
          <article class="main" data-testid="detail-{slot.timer.key}" data-tone={slot.tone}>
            <h2 class="ell">{slot.name}</h2>
            <p class="time">{slot.value}</p>
            <p class="hint ell">{slot.note}</p>
          </article>
          <article class="ring" data-testid="detail-{slot.ring.key}">
            <h2 class="grow ell">Timer {slot.slot}</h2>
            <p>{slot.status === 'ringing' ? 'Alarm on' : slot.ringText}</p>
          </article>
        </section>
      {/each}
    </div>
  {/if}
  {#if board.quiet && countdown.length > 0}
    <div class="card quiet" data-testid="timer-countdown">
      {#each countdown as entry (entry.key)}
        {@const reading = describe(entry, now)}
        <p class="ell" data-testid="timer-countdown-{entry.key}" data-tone={reading.tone}>
          {reading.note ? reading.value : `${reading.title} · ${reading.value}`}
        </p>
      {/each}
    </div>
  {/if}
  <div class="others">
    {#each board.others as entry (entry.key)}
      {@const reading = describe(entry, now)}
      <article class="card fact" data-testid="detail-{entry.key}" data-tone={reading.tone}>
        <h2>{entry.label}</h2>
        <p class="read">{reading.value}</p>
        {#if reading.title !== entry.label}
          <p>{reading.title}</p>
        {/if}
        {#if reading.detail}
          <p class="muted">{reading.detail}</p>
        {/if}
        <dl class="facts">
          {#each attributeRows(entry, now) as [name, value] (name)}
            <dt class="muted">{name}</dt>
            <dd>{value}</dd>
          {/each}
        </dl>
      </article>
    {:else}
      {#if board.slots.length === 0}
        <p class="card muted">This is no longer reported.</p>
      {/if}
    {/each}
  </div>
</div>

<style>
  .board {
    display: flex;
    flex: 1;
    flex-direction: column;
    gap: var(--gap);
    min-height: 0;
  }

  /* Three fixed columns of one fixed height. A slot keeps its column whatever the others report. */
  .slots {
    display: grid;
    flex: none;
    grid-template-columns: repeat(3, minmax(0, 1fr));
    grid-template-rows: minmax(0, 1fr);
    gap: var(--gap);
    height: 304px;
  }

  .slot {
    display: flex;
    flex-direction: column;
    gap: 8px;
    grid-row: 1;
    overflow: hidden;
  }

  [data-timer='1'] {
    grid-column: 1;
  }

  [data-timer='2'] {
    grid-column: 2;
  }

  [data-timer='3'] {
    grid-column: 3;
  }

  .main {
    display: flex;
    flex: 1;
    flex-direction: column;
    justify-content: center;
    min-height: 0;
  }

  .main > h2 {
    font: var(--value);
    letter-spacing: -1px;
  }

  .time {
    overflow: hidden;
    font: var(--display);
    font-variant-numeric: tabular-nums;
    letter-spacing: -3px;
    white-space: nowrap;
  }

  .hint {
    height: 28px;
    color: var(--muted);
  }

  .ring {
    display: flex;
    flex: none;
    align-items: center;
    gap: 12px;
    padding-top: 12px;
    border-top: 1px solid var(--line);
    font: var(--label);
  }

  .ring > h2 {
    color: var(--muted);
    font: var(--label);
    letter-spacing: 0;
  }

  [data-status='active'] .time {
    color: var(--primary);
  }

  [data-status='paused'] .time,
  [data-status='idle'] .time {
    color: var(--muted);
  }

  [data-status='unknown'] .time {
    color: var(--muted);
    font-style: italic;
  }

  [data-status='ringing'] {
    background: var(--attention);
    color: var(--on-attention);
  }

  [data-status='ringing'] .hint,
  [data-status='ringing'] .ring > h2 {
    color: inherit;
  }

  [data-status='ringing'] .ring {
    border-top-color: currentColor;
  }

  .quiet {
    flex: none;
    max-height: 96px;
    overflow: hidden;
  }

  /* Whatever is in the group but in no slot, such as the name helpers, stays readable here. */
  .others {
    display: grid;
    flex: 1;
    grid-template-columns: repeat(3, minmax(0, 1fr));
    gap: var(--gap);
    align-content: start;
    align-items: start;
    min-height: 0;
    overflow-y: auto;
    touch-action: pan-y;
  }

  .read {
    font: var(--value);
    letter-spacing: -1px;
  }
</style>
