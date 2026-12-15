<script lang="ts">
  import { heldPress } from '../held-press.ts'
  import {
    BLANK_VIEW,
    SPEAKERS,
    SPEAKER_LABELS,
    createTransport,
    type Transport,
    type TransportSession,
    type TransportView,
  } from './playback.ts'

  // Test-mounted only (OP1190, volume steps OP1225). The session is always injected, never imported.
  let { session, capabilities }: { session: TransportSession; capabilities: readonly string[] } = $props()

  let transport: Transport | null = null
  let view = $state.raw<TransportView>(BLANK_VIEW)

  // One control per session and grant. A change of either starts a fresh one.
  $effect(() => {
    const next = createTransport(session, capabilities)
    const stop = next.view.subscribe((value) => (view = value))
    transport = next
    return () => {
      stop()
      next.destroy()
      if (transport === next) transport = null
    }
  })
</script>

<section class="transport" data-testid="transport" data-selected={view.selected} aria-label="Speaker playback">
  {#each SPEAKERS as speaker (speaker)}
    <button
      use:heldPress
      type="button"
      class="choice"
      data-testid="select-{speaker}"
      aria-pressed={view.selected === speaker}
      onclick={() => transport?.select(speaker)}
    >
      {SPEAKER_LABELS[speaker]}
    </button>
  {/each}
  {#key view.selected + view.action + view.canPress}
    <button
      use:heldPress
      type="button"
      class="playback"
      data-testid="playback"
      data-status={view.status}
      aria-busy={view.status === 'pending' ? true : undefined}
      disabled={!view.canPress}
      onclick={() => transport?.press()}
    >
      {view.action}
    </button>
  {/key}
  <p
    class="status"
    data-testid="playback-status"
    data-status={view.status}
    data-state={view.playback ?? undefined}
    data-reason={view.reason ?? undefined}
    aria-live="polite"
  >
    <span class="value ell">{view.value}</span>
    <span class="note ell">{view.note}</span>
  </p>
  {#if view.volume}
    {@const volume = view.volume}
    <!-- A held button belongs to the speaker and level where the gesture began. -->
    {@const identity = view.selected + ':' + volume.level + ':' + volume.status}
    <div class="level" data-testid="volume">
      {#key identity}
        <button
          use:heldPress
          type="button"
          class="step"
          data-testid="volume-down"
          data-status={volume.status}
          aria-label="Volume down"
          disabled={volume.down === null}
          onclick={() => transport?.step(-1)}
        >
          &minus;
        </button>
      {/key}
      <p
        class="status"
        data-testid="volume-status"
        data-status={volume.status}
        data-reason={volume.reason ?? undefined}
        aria-live="polite"
      >
        <span class="value ell" data-testid="volume-value">{volume.value}</span>
        <span class="note ell">{volume.note}</span>
      </p>
      {#key identity}
        <button
          use:heldPress
          type="button"
          class="step"
          data-testid="volume-up"
          data-status={volume.status}
          aria-label="Volume up"
          disabled={volume.up === null}
          onclick={() => transport?.step(1)}
        >
          +
        </button>
      {/key}
    </div>
  {/if}
</section>

<style>
  .transport {
    display: grid;
    grid-template: var(--tap) var(--tap) / repeat(2, minmax(0, 1fr));
    gap: var(--gap);
    padding: var(--gap);
    background-color: var(--canvas);
    color: var(--ink);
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
  .choice[aria-pressed='true'] {
    border-color: var(--primary);
    background-color: var(--selected);
    color: var(--on-selected);
  }
  .level {
    display: grid;
    grid-column: 1 / -1;
    grid-template: var(--tap) / var(--tap) minmax(0, 1fr) var(--tap);
    gap: var(--gap);
  }
  .playback:disabled,
  .step:disabled {
    border-style: dashed;
    background-color: var(--high);
    color: var(--muted);
  }
  .playback[data-status='pending'],
  .step[data-status='pending'] {
    border-color: var(--attention);
    background-color: var(--attention);
    color: var(--on-attention);
  }
  .status {
    display: grid;
    grid-template: minmax(0, 1fr) minmax(0, 1fr) / minmax(0, 1fr);
    margin: 0;
  }
  .ell {
    overflow: hidden;
    white-space: nowrap;
    text-overflow: ellipsis;
  }
  .value {
    font: var(--value);
  }
  .note {
    font: var(--detail);
    color: var(--muted);
  }
  .status[data-status='fault'] .note {
    color: var(--on-error);
    background-color: var(--error);
  }
</style>
