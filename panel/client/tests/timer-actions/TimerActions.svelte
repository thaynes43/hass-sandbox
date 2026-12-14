<script lang="ts">
  import { BLANK_VIEW, SLOTS, buttonsOf, createTimerActions, type TimerActions, type TimerSession, type TimersView } from './timer-actions.ts'

  // Test-mounted only (OP1206). The session is always injected, never imported.
  let { session, capabilities }: { session: TimerSession; capabilities: readonly string[] } = $props()

  let actions: TimerActions | null = null
  let view = $state.raw<TimersView>(BLANK_VIEW)

  // One set of controls per session and grant. A change of either starts a fresh one.
  $effect(() => {
    const next = createTimerActions(session, capabilities)
    const stop = next.view.subscribe((value) => (view = value))
    actions = next
    return () => {
      stop()
      next.destroy()
      if (actions === next) actions = null
    }
  })
</script>

<section class="timers" data-testid="timer-actions" aria-label="Kitchen timers">
  {#each SLOTS as slot (slot)}
    {@const timer = view[slot]}
    <div class="timer" role="group" aria-label="Timer {slot}">
      <p
        class="status"
        data-testid="timer{slot}-status"
        data-status={timer.status}
        data-state={timer.reading?.state}
        data-reason={timer.reason ?? undefined}
        data-action={timer.action ?? undefined}
        aria-live="polite"
      >
        <span class="name ell">Timer {slot}</span>
        <span class="value ell">{timer.remaining}</span>
        <span class="label ell">{timer.label}</span>
        <span class="note ell">{timer.note}</span>
      </p>
      <div class="buttons">
        {#each buttonsOf(slot) as button (button.id)}
          {@const armed = timer.status === 'armed' && button.verb === 'cancel'}
          <button
            type="button"
            data-testid={button.id}
            data-armed={armed ? '' : undefined}
            aria-busy={timer.status === 'pending' && timer.action === button.verb ? true : undefined}
            disabled={!timer.enabled.includes(button.verb)}
            onclick={() => actions?.press(button.id)}
          >
            {armed ? 'Tap again' : button.label}
          </button>
        {/each}
      </div>
    </div>
  {/each}
</section>

<style>
  .timers {
    display: grid;
    gap: var(--gap);
    padding: var(--gap);
    background-color: var(--canvas);
    color: var(--ink);
  }
  .timer {
    display: grid;
    grid-template-columns: minmax(0, 1fr) minmax(0, 2fr);
    align-items: center;
    gap: var(--gap);
    padding: var(--gap);
    border: 2px solid var(--line);
    border-radius: var(--card);
    background-color: var(--surface);
  }
  .status {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
    margin: 0;
  }
  .buttons {
    display: grid;
    grid-auto-flow: column;
    grid-auto-columns: minmax(0, 1fr);
    gap: var(--gap);
  }
  button {
    box-sizing: border-box;
    min-height: var(--tap);
    border: 2px solid var(--line);
    border-radius: var(--control);
    background-color: var(--surface);
    color: var(--ink);
    font: var(--label);
  }
  button:disabled {
    border-style: dashed;
    background-color: var(--high);
    color: var(--muted);
  }
  button[aria-busy='true'] {
    border-color: var(--attention);
    background-color: var(--attention);
    color: var(--on-attention);
  }
  button[data-armed] {
    border-color: var(--error);
    background-color: var(--error);
    color: var(--on-error);
  }
  .ell {
    overflow: hidden;
    white-space: nowrap;
    text-overflow: ellipsis;
  }
  .name,
  .label {
    font: var(--label);
    color: var(--muted);
  }
  .value {
    font: var(--value);
  }
  .note {
    font: var(--detail);
    color: var(--muted);
  }
  /* Hold their lines, so a value or note that arrives moves nothing. */
  .value:empty::before,
  .note:empty::before {
    content: '\a0';
  }
  .status[data-state='ringing'] .label,
  .status[data-status='armed'] .note {
    color: var(--on-attention);
    background-color: var(--attention);
  }
  .status[data-status='fault'] .note {
    color: var(--on-error);
    background-color: var(--error);
  }
</style>
