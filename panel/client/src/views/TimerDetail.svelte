<script lang="ts">
  import FactCard from './FactCard.svelte'
  import { timerEpoch } from '../core/card-epoch.ts'
  import { sheetKeys } from '../core/first-read.ts'
  import { pageChime } from '../core/timer-chime.ts'
  import { timerFacts, timerName } from '../core/timer-facts.ts'
  import { timerControls } from '../core/timer-send.ts'
  import { timerBoard } from '../core/timer-view.ts'
  import { type Entry } from '../core/view-model.ts'
  import { foreground, session, storage, view } from '../shell/runtime.ts'

  // Takes the place of the sheets in the detail area, under its header.
  let { entries, now }: { entries: readonly Entry[]; now: number } = $props()

  const board = $derived(timerBoard(entries, now))
  // A timer's name is on its slot already.
  const others = $derived(board.others.filter(({ kind }) => !board.slots.length || kind !== 'input_text'))

  // Each session has buttons of its own. While the connection is away only their places stay.
  const live = session.state
  const keys = import.meta.env.VITE_PANEL_CONTROLS === '1' ? sheetKeys(session.state, 'timer') : undefined
  const chime = $derived(import.meta.env.VITE_PANEL_CONTROLS === '1' && $keys ? pageChime({ view, session, storage }) : null)
  // A number, so a message that changes nothing about the connection leaves the buttons as they are.
  const epoch = $derived($keys && $live && $foreground ? timerEpoch() : undefined)
  const controls = $derived(import.meta.env.VITE_PANEL_CONTROLS === '1' && epoch !== undefined && chime ? timerControls(epoch, chime.quiet) : null)
  const panel = $derived(controls?.view)
  const sound = $derived(chime?.status)
  $effect(() => controls?.observe(board.slots))
  $effect(() => controls?.destroy)
</script>

<div class="board" data-testid="timer-detail" data-slots={board.slots.length}>
  {#if board.slots.length > 0}
    <div class="slots" class:tall={!!$keys}>
      {#each board.slots as slot (slot.slot)}
        {@const { total, note, share } = timerFacts(slot, now)}
        <section class="card slot" data-timer={slot.slot} data-status={slot.status}>
          <article class="main" data-testid="detail-{slot.timer.key}" data-tone={slot.tone}>
            <h2 class="ell">{timerName(slot.name)}</h2>
            <p class="time">{slot.value}</p>
            <p class="hint ell">{total}{total && note && ' · '}{note}</p>
            {#if slot.status === 'active' || slot.status === 'paused'}
              <p class="spent"><span style:transform="scaleX({share})"></span></p>
            {/if}
          </article>
          <article class="ring" data-testid="detail-{slot.ring.key}">
            <h2 class="grow ell">Timer {slot.slot}</h2>
            <p class="ell" role="status" data-testid="timer{slot.slot}-note">{$panel?.slots[slot.slot].note || (slot.status === 'ringing' ? 'Alarm on' : slot.ringText)}</p>
          </article>
          {#if $panel?.mode === 'ready'}
            {@const { act, armed, sending, adding } = $panel.slots[slot.slot]}
            <div class="actions">
              {#if slot.status === 'ringing'}
                <button type="button" class="chip primary" data-testid="timer{slot.slot}-stop" aria-busy={sending === 'stop'}
                  disabled={!act.stop} onclick={act.stop}>{sending ? 'Stopping…' : 'Stop'}</button>
              {:else if slot.status === 'active' || slot.status === 'paused'}
                <button type="button" class="chip tint" data-testid="timer{slot.slot}-add" class:busy={adding} aria-busy={adding > 0}
                  disabled={!act.add} onclick={act.add}>+{adding || 1} min</button>
                <button type="button" class="chip cancel" class:fail={armed} data-testid="timer{slot.slot}-cancel" aria-busy={sending === 'cancel'}
                  disabled={!act.cancel} onclick={act.cancel}>{sending === 'cancel' ? 'Canceling…' : armed ? 'Tap again to cancel' : 'Cancel'}</button>
              {/if}
            </div>
          {/if}
        </section>
      {/each}
    </div>
    <div class="row">
      {#if chime && $sound !== 'unsupported'}
        <button type="button" class="chip" class:tint={$sound === 'on'} class:warn={$sound === 'blocked'} data-testid="timer-sound"
          aria-pressed={$sound === 'on'} onclick={chime.tap}>
          {$sound === 'on' ? 'Sound on' : $sound === 'blocked' ? 'Tap for sound' : 'Turn on sound'}
        </button>
        <p class="muted">{$sound === 'off' ? 'This screen stays silent when a timer is done.' : 'Chimes on this screen in Home and rooms.'}</p>
      {/if}
      {#if $panel?.mode !== 'ready'}
        {#if $keys}
          <p class="muted" role="status">The timer buttons come back with the connection.</p>
        {:else}
          <p class="muted" data-testid="timer-view-only">View only. Timer buttons are not available here.</p>
        {/if}
      {/if}
    </div>
  {/if}
  <div class="others">
    {#each others as entry (entry.key)}
      <FactCard {entry} {now} look="read" />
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

  .slots.tall {
    height: 392px;
  }

  /* Its height is held in every state, so the readings above never move. */
  .actions {
    display: flex;
    flex: none;
    gap: 12px;
    height: var(--tap);
  }

  .actions > button {
    flex: 1;
  }

  .cancel:not(.fail) {
    background: var(--high);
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

  .spent {
    height: 8px;
    overflow: hidden;
    border-radius: 4px;
    background: color-mix(in srgb, var(--ink) 12%, transparent);
  }

  .spent > span {
    display: block;
    height: 100%;
    background: var(--cue-kitchen);
    transform-origin: 0 0;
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
</style>
