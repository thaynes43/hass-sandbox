<script lang="ts">
  import { onDestroy, untrack } from 'svelte'
  import { devicePress } from './device-press.ts'
  import { cardEpoch, cardRequest } from '../core/card-actions.ts'
  import { firstRead, type Keys, type Waiting } from '../core/first-read.ts'
  import { noticeControl, OFF, type Live } from '../core/notice-control.ts'
  import FirstRead from './FirstRead.svelte'

  let { keys, live, count, onDisplay, ondismissed }: {
    /** There is one of these for each session, so a question asked in one is never answered in the next. */
    keys: Keys
    live: Live
    count: number
    /** True while the notice being read is the one on every display. */
    onDisplay: boolean
    ondismissed: () => void
  } = $props()

  const { epoch, back } = untrack(() => keys)
  let view = $state.raw(OFF)
  let waiting = $state.raw<Waiting>('')
  const { press, move, cancel, keyPress, invoke } = devicePress()
  const control = noticeControl(
    async (body) => {
      if (cardEpoch() !== epoch) throw new Error('unavailable')
      return cardRequest<unknown>('notice', epoch, body)
    },
    (next) => (view = next),
    () => ondismissed(),
  )
  const first = firstRead(control.open, next => waiting = next, back)
  onDestroy(() => {
    first.close()
    void control.close()
  })

  $effect(() => {
    const now = live
    untrack(() => void control.follow(now))
  })

  // Built as the finger lands, so a notice that changes before it lifts is not the one asked about.
  const armFor = (seen: Live) => () => void control.arm(seen)

  const working = $derived(view.phase === 'busy')
</script>

{#snippet button(id: string, label: string, act: () => void, danger = false)}
  <button
    type="button"
    class="chip"
    class:danger
    data-testid={id}
    disabled={working}
    onpointerdown={(event) => press(event, act)}
    onpointermove={move}
    onpointercancel={cancel}
    onkeydown={(event) => keyPress(event, act)}
    onblur={cancel}
    onclick={(event) => invoke(event, act)}
  >{label}</button>
{/snippet}

{#if view.phase !== 'off'}
  <div class="actions" aria-busy={working} data-testid="notice-actions" data-phase={view.phase}>
    {#if view.target}
      <p class="ask" role="alert" data-testid="notice-confirm">Dismiss “<span>{view.target.text}</span>” on every display?</p>
      {@render button('notice-dismiss-confirm', working ? 'Dismissing…' : 'Dismiss', () => void control.confirm(), true)}
      {@render button('notice-keep', 'Keep', () => void control.keep())}
    {:else}
      <p class="ask muted" role="status" data-testid="notice-action-note">{working ? 'Updating…' : view.note}</p>
      {#if live.paused}
        {@render button('notice-resume', 'Resume rotation', () => void control.setPaused(false))}
      {:else if count > 1}
        {@render button('notice-pause', 'Pause rotation', () => void control.setPaused(true))}
      {/if}
      {#if onDisplay}
        {@render button('notice-dismiss', 'Dismiss…', armFor(live))}
      {/if}
    {/if}
  </div>
{:else}
  <FirstRead what="notice buttons" {waiting} again={first.again} />
{/if}

<style>
  .actions {
    display: flex;
    flex: none;
    align-items: center;
    gap: 12px;
    min-height: var(--tap);
  }

  .ask {
    display: -webkit-box;
    flex: 1;
    min-width: 0;
    overflow: hidden;
    font: var(--label);
    -webkit-box-orient: vertical;
    -webkit-line-clamp: 2;
    line-clamp: 2;
  }

  .chip {
    flex: none;
    min-width: 150px;
    background: var(--high);
    touch-action: manipulation;
  }

  .chip.danger {
    background: var(--error);
    color: var(--on-error);
  }

  .chip:disabled {
    opacity: 0.6;
  }

  .chip:focus-visible {
    outline: 3px solid var(--primary);
    outline-offset: 2px;
  }
</style>
