<script lang="ts">
  import { onDestroy, untrack } from 'svelte'
  import { devicePress } from './device-press.ts'
  import { cardEpoch, cardRequest, finish } from '../core/card-actions.ts'
  import type { Keys } from '../core/first-read.ts'
  import { noticeControl, OFF } from '../core/notice-control.ts'
  import type { Notice } from '../core/notice-view.ts'
  import FirstRead from './FirstRead.svelte'

  let { keys, paused, notices, shown, asks, ongone }: {
    /** There is one of these for each session, so a question asked in one is never answered in the next. */
    keys: Keys
    paused: boolean
    /** The list as it is now, and the one of it that is being read. */
    notices: readonly Notice[]
    shown: Notice
    /** Tells what the question on screen is about, and then that there is none any more. */
    asks: (notice?: Notice | null) => void
    /** It was dismissed, or went under the question. Nobody is held on it any more. */
    ongone: () => void
  } = $props()

  const { epoch } = untrack(() => keys)
  let view = $state.raw(OFF)
  const { press, move, cancel, keyPress, invoke } = devicePress()
  const control = noticeControl(
    async (body) => {
      if (cardEpoch() !== epoch) throw new Error('unavailable')
      const answer = cardRequest<unknown>('notice', epoch, body)
      // The gateway holds the notice before it clears it. A room that opens after Close waits for both.
      return body.op === 'clear' ? finish(answer) : answer
    },
    (next) => {
      if (next.target !== view.target) asks(next.target)
      view = next
    },
    () => ongone(),
  )
  onDestroy(() => {
    control.close()
    asks()
  })

  $effect(() => {
    const now = notices
    untrack(() => control.follow(now))
  })

  // Built as the finger lands, so a notice that changes before it lifts is not the one asked about.
  const armFor = (seen: Notice) => () => control.arm(seen)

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
  <div class="actions" aria-busy={working}>
    {#if view.target}
      <p class="ask" role="alert" data-testid="notice-confirm">Dismiss “<span>{view.target.text}</span>” on every display?</p>
      {@render button('notice-dismiss-confirm', working ? 'Dismissing…' : 'Dismiss', () => void control.confirm(), true)}
      {@render button('notice-keep', 'Keep', () => control.keep())}
    {:else}
      <p class="ask muted" role="status" data-testid="notice-action-note">{working ? 'Updating…' : view.note}</p>
      {#if paused}
        {@render button('notice-resume', 'Resume rotation', () => void control.setPaused(false))}
      {:else if notices.length > 1}
        {@render button('notice-pause', 'Pause rotation', () => void control.setPaused(true))}
      {/if}
      {#if shown.active}
        {@render button('notice-dismiss', 'Dismiss…', armFor(shown))}
      {/if}
    {/if}
  </div>
{:else}
  <FirstRead what="notice buttons" read={control.open} {keys} />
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
