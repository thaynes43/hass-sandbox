<script lang="ts">
  import {
    DEFAULT_LABELS,
    ROOM_VIEW_ID,
    blankView,
    createRoomControl,
    type ControlKind,
    type ControlSession,
    type ControlView,
    type RoomControl,
  } from './room-control.ts'

  // Test-mounted only (OP1178). The session is always injected, never imported.
  let {
    session,
    kind,
    capabilities,
    label = DEFAULT_LABELS[kind],
    viewId = ROOM_VIEW_ID,
  }: {
    session: ControlSession
    kind: ControlKind
    capabilities: readonly string[]
    label?: string
    viewId?: string
  } = $props()

  let control: RoomControl | null = null
  let seen = $state.raw<ControlView | null>(null)
  const view = $derived(seen?.kind === kind ? seen : blankView(kind))

  // One control per session, kind and grant. A change of any of them starts a fresh one.
  $effect(() => {
    const next = createRoomControl(session, kind, { capabilities, viewId })
    const stop = next.view.subscribe((value) => (seen = value))
    control = next
    return () => {
      stop()
      next.destroy()
      if (control === next) control = null
    }
  })
</script>

<button
  type="button"
  class="control"
  data-testid="room-control-{kind}"
  data-control={kind}
  data-status={view.status}
  data-on={view.on === null ? undefined : view.on ? 'true' : 'false'}
  data-reason={view.reason ?? undefined}
  aria-pressed={view.on === null ? undefined : view.on}
  aria-busy={view.status === 'pending' ? true : undefined}
  disabled={!view.canPress}
  onclick={() => control?.press()}
>
  <span class="label ell" data-testid="room-control-label">{label}</span>
  <span class="value ell" data-testid="room-control-value">{view.value}</span>
  <span class="note ell" data-testid="room-control-note" aria-live="polite">{view.note}</span>
</button>

<style>
  .control {
    display: grid;
    grid-template: 24px 40px 22px / minmax(0, 1fr);
    gap: 4px;
    box-sizing: border-box;
    width: 100%;
    min-height: var(--tap);
    padding: var(--gap);
    border: 2px solid var(--line);
    border-radius: var(--control);
    background-color: var(--surface);
    color: var(--ink);
    text-align: left;
  }
  .ell {
    overflow: hidden;
    white-space: nowrap;
    text-overflow: ellipsis;
  }
  .label {
    font: var(--label);
  }
  .value {
    font: var(--value);
  }
  .note {
    font: var(--detail);
    color: var(--muted);
  }
  .control[data-on='true'] {
    border-color: var(--primary);
    background-color: var(--selected);
    color: var(--on-selected);
  }
  .control[data-on='true'] .note {
    color: var(--on-selected);
  }
  .control[data-status='pending'],
  .control[data-status='busy'] {
    border-color: var(--attention);
    background-color: var(--attention);
    color: var(--on-attention);
  }
  .control[data-status='fault'] {
    border-color: var(--on-error);
    background-color: var(--error);
    color: var(--on-error);
  }
  .control[data-status='pending'] .note,
  .control[data-status='busy'] .note {
    color: var(--on-attention);
  }
  .control[data-status='fault'] .note {
    color: var(--on-error);
  }
  .control[data-status='confirmed'] {
    border-color: var(--primary);
  }
  .control[data-status='disabled'],
  .control[data-status='unavailable'],
  .control[data-status='stale'] {
    border-style: dashed;
    border-color: var(--line);
    background-color: var(--high);
    color: var(--muted);
  }
  .control[data-status='disabled'] .note,
  .control[data-status='unavailable'] .note,
  .control[data-status='stale'] .note {
    color: var(--muted);
  }
</style>
