<script lang="ts">
  import {
    ACCESS_VIEW_ID,
    DEFAULT_LABELS,
    blankView,
    createAccessControl,
    type AccessControl,
    type AccessKind,
    type AccessSession,
    type AccessView,
  } from './access-control.ts'

  // Test-mounted only (OP1184). The session is always injected, never imported.
  let {
    session,
    kind,
    capabilities,
    label = DEFAULT_LABELS[kind],
    viewId = ACCESS_VIEW_ID,
  }: {
    session: AccessSession
    kind: AccessKind
    capabilities: readonly string[]
    label?: string
    viewId?: string
  } = $props()

  let control: AccessControl | null = null
  let seen = $state.raw<AccessView | null>(null)
  const view = $derived(seen?.kind === kind ? seen : blankView(kind))

  // One control per session, kind and grant. A change of any of them starts a fresh one, with nothing armed.
  $effect(() => {
    const next = createAccessControl(session, kind, { capabilities, viewId })
    const stop = next.view.subscribe((value) => (seen = value))
    control = next
    return () => {
      stop()
      next.destroy()
      if (control === next) control = null
    }
  })
</script>

<!-- The three buttons keep their places whatever the state, so a second tap never lands on a different one. -->
<section
  class="access"
  data-testid="access-control-{kind}"
  data-control={kind}
  data-status={view.status}
  data-reading={view.reading ?? undefined}
  aria-label={label}
  aria-busy={view.status === 'pending' ? true : undefined}
>
  <span class="label ell" data-testid="{kind}-label">{label}</span>
  <span class="value ell" data-testid="{kind}-value">{view.value}</span>
  <span
    class="note ell"
    data-testid="{kind}-status"
    data-status={view.status}
    data-outcome={view.outcome ?? undefined}
    data-reason={view.reason ?? undefined}
    data-waiting={view.waiting ?? undefined}
    role="status"
    aria-live="polite">{view.note}</span
  >
  <button
    type="button"
    class="action intent ell"
    data-testid="{kind}-intent"
    disabled={!view.canIntent}
    onclick={() => control?.intent()}>{view.intentLabel}</button
  >
  <button
    type="button"
    class="action confirm ell"
    data-testid="{kind}-confirm"
    disabled={!view.canConfirm}
    onclick={() => control?.confirm()}>{view.confirmLabel}</button
  >
  <button
    type="button"
    class="action cancel ell"
    data-testid="{kind}-cancel"
    disabled={!view.canCancel}
    onclick={() => control?.cancel()}>Cancel</button
  >
</section>

<style>
  .access {
    display: grid;
    grid-template: 24px 40px 22px var(--tap) / repeat(3, minmax(0, 1fr));
    gap: 4px var(--gap);
    box-sizing: border-box;
    width: 100%;
    padding: var(--gap);
    border: 2px solid var(--line);
    border-radius: var(--card);
    background-color: var(--surface);
    color: var(--ink);
  }
  .ell {
    overflow: hidden;
    white-space: nowrap;
    text-overflow: ellipsis;
  }
  .label,
  .value,
  .note {
    grid-column: 1 / -1;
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
  .action {
    box-sizing: border-box;
    min-height: var(--tap);
    padding: 0 var(--gap);
    border: 2px solid var(--line);
    border-radius: var(--control);
    background-color: var(--surface);
    color: var(--ink);
    font: var(--label);
  }
  .confirm {
    border-color: var(--primary);
    background-color: var(--primary);
    color: var(--on-primary);
  }
  .action:disabled {
    border-style: dashed;
    border-color: var(--line);
    background-color: var(--high);
    color: var(--muted);
  }
  .access[data-status='armed'],
  .access[data-status='pending'],
  .access[data-status='busy'] {
    border-color: var(--attention);
    background-color: var(--attention);
    color: var(--on-attention);
  }
  .access[data-status='armed'] .note,
  .access[data-status='pending'] .note,
  .access[data-status='busy'] .note {
    color: var(--on-attention);
  }
  .access[data-status='fault'],
  .access[data-status='failed'] {
    border-color: var(--on-error);
    background-color: var(--error);
    color: var(--on-error);
  }
  .access[data-status='fault'] .note,
  .access[data-status='failed'] .note {
    color: var(--on-error);
  }
  .access[data-status='confirmed'] {
    border-color: var(--primary);
  }
  .access[data-status='disabled'],
  .access[data-status='unavailable'],
  .access[data-status='stale'] {
    border-style: dashed;
    border-color: var(--line);
    background-color: var(--high);
    color: var(--muted);
  }
</style>
