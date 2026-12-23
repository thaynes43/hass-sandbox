<script lang="ts">
  import { onDestroy } from 'svelte'
  import { tileEpoch, tileRequest } from '../core/card-actions.ts'
  import { createTimerControls } from '../core/timer-actions.ts'
  import { pageChime } from '../core/timer-chime.ts'
  import type { TimerBoard } from '../core/timer-view.ts'
  import { detail, session, storage, view } from '../shell/runtime.ts'
  import { devicePress } from './device-press.ts'

  let { board, count }: { board: TimerBoard; count: number } = $props()
  const chime = pageChime({ session, storage, view })
  const sound = chime.status
  const controls = createTimerControls({
    epoch: tileEpoch(), current: tileEpoch, onStop: chime.quiet, request: (epoch, body) => tileRequest('timer', epoch, body),
  })
  const panel = controls.view
  const { press, move, cancel, keyPress, invoke } = devicePress()
  $effect(() => controls.observe(board.slots))
  onDestroy(controls.destroy)

  function open() {
    detail.set({ title: 'Timers', group: 'timers' })
  }
</script>

<div class="card group alarm" data-slot="home.timers" data-testid="group-timers" data-count={count}>
  <div class="bar">
    <button type="button" class="details" data-testid="timer-details" onclick={open}>Timers · Details ›</button>
    {#if $sound === 'blocked' || $sound === 'off'}
      <button type="button" class="unlock" data-testid="alarm-sound" onclick={chime.tap}>{$sound === 'off' ? 'Turn on sound' : 'Tap for sound'}</button>
    {/if}
  </div>
  <div class="list" data-testid="timer-glance" data-rows={board.rows.length}>
    {#each board.rows as row (row.slot)}
      {@const action = $panel.slots[row.slot]}
      {#if row.status === 'ringing'}
        <button type="button" class="alarm-row" data-timer={row.slot} data-status={row.status}
          data-testid="timer{row.slot}-tile-stop" aria-busy={!!action.sending} disabled={!action.stop}
          onpointerdown={event => press(event, action.stop)} onpointermove={move} onpointercancel={cancel} onblur={cancel}
          onkeydown={event => keyPress(event, action.stop)} onclick={event => invoke(event, action.stop)}>
          <span class="name" data-testid="entry-{row.key}">{row.name} done</span>
          <span class="action" role="status">
            {action.sending ? 'Stopping…' : action.note || (action.stop ? 'Stop' : 'Ringing')}
          </span>
        </button>
      {:else}
        <button type="button" data-timer={row.slot} data-status={row.status} data-testid="entry-{row.key}" onclick={open}>
          <span class="name">{row.name}</span>
          <span>{row.status === 'paused' ? 'Paused · ' : ''}{row.value}</span>
        </button>
      {/if}
    {/each}
  </div>
</div>

<style>
  .alarm { --pad: 8px; }
  .bar, .list button {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    font: var(--label);
  }
  .bar button { min-height: 40px; }
  .details { flex: 1; color: var(--primary); }
  .unlock { color: var(--attention); }
  .list {
    display: grid;
    flex: 1;
    gap: 4px;
    grid-auto-rows: minmax(42px, 1fr);
    min-height: 0;
  }
  .list button { min-height: 0; padding-inline: 10px; border-radius: var(--control); }
  .list .alarm-row { background: var(--attention); color: var(--on-attention); }
  .name { min-width: 0; white-space: nowrap; text-overflow: ellipsis; overflow: hidden; }
  .action { max-width: 65%; text-align: right; }
  .alarm-row:enabled .action { font-weight: 700; }
  .list[data-rows='1'] .alarm-row {
    flex-direction: column;
    justify-content: center;
    font: var(--value);
  }
  .list[data-rows='1'] .name { max-width: 100%; }
  .list[data-rows='1'] .action { max-width: 100%; text-align: center; }
</style>
