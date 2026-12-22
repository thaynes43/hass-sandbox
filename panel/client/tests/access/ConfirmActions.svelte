<script lang="ts">
  import { tick } from 'svelte'
  import {
    blankView,
    createAccessControl,
    type AccessControl,
    type AccessKind,
    type AccessSession,
    type AccessView,
  } from './access-control.ts'

  // Offline-only: one mounted row belongs to one exact injected device session.
  let { session, kind, capabilities, label }: {
    session: AccessSession
    kind: AccessKind
    capabilities: readonly string[]
    label: string
  } = $props()

  type Action = 'intent' | 'confirm' | 'cancel'
  type Gesture = {
    action: Action
    node: globalThis.HTMLButtonElement
    control: AccessControl
    revision: number
    pointer: number | null
    key: string | null
    x: number
    y: number
    released: boolean
  }

  // Ordinary state updates may replace a whole tile without changing the target.
  const targetLabel = $derived(label)
  let seen = $state.raw<AccessView | null>(null)
  const view = $derived(seen?.kind === kind ? seen : blankView(kind))
  let control: AccessControl | null = null
  let bound: { session: AccessSession; kind: AccessKind; label: string; grant: string } | null = null
  let gesture: Gesture | null = null
  let revision = 0
  let row: globalThis.HTMLElement
  let cancelButton: globalThis.HTMLButtonElement
  let transferringFocus = false

  function interrupt() {
    gesture = null
    control?.cancel()
  }

  function current(): boolean {
    return bound !== null && bound.session === session && bound.kind === kind &&
      bound.label === label && bound.grant === capabilities.join('\0')
  }

  function allowed(action: Action): boolean {
    if (!current()) return false
    return action === 'intent' ? view.canIntent : action === 'confirm' ? view.canConfirm : view.canCancel
  }

  function run(action: Action) {
    if (!allowed(action) || !control) return
    const next = control
    transferringFocus = action === 'intent' && row.contains(row.ownerDocument.activeElement)
    const changed = next[action]()
    if (transferringFocus) {
      // Disabling the intent can blur it. Transfer to Cancel after the DOM has
      // updated, never to Confirm, and ignore only that transient empty focus.
      void tick().then(() => {
        if (changed && control === next && view.status === 'armed') cancelButton.focus({ preventScroll: true })
        transferringFocus = false
      })
    }
  }

  $effect(() => {
    const next = createAccessControl(session, kind, { capabilities })
    bound = { session, kind, label: targetLabel, grant: capabilities.join('\0') }
    gesture = null
    let signature = ''
    const stop = next.view.subscribe((value) => {
      const nextSignature = [value.status, value.reading, value.outcome, value.confirmLabel].join('|')
      if (nextSignature !== signature) {
        signature = nextSignature
        revision += 1
        gesture = null
      }
      seen = value
    })
    control = next
    // A fresh epoch, even with the same reading, invalidates a gesture.
    let epoch: number | null | undefined
    const stopEpoch = session.state.subscribe((state) => {
      if (epoch !== state.epoch) {
        epoch = state.epoch
        revision += 1
        gesture = null
      }
    })
    return () => {
      stop()
      stopEpoch()
      next.destroy()
      gesture = null
      if (control === next) control = null
    }
  })

  // Pointer clicks need a matching press and release. Keyboard actions run on
  // release, never key repeat. Native clicks remain available to assistive tech.
  function guard(node: globalThis.HTMLButtonElement, action: Action) {
    let blockClick = false
    const begin = (pointer: number | null, key: string | null, x = 0, y = 0) => {
      gesture = null
      if (!control || !allowed(action)) return
      gesture = { action, node, control, revision, pointer, key, x, y, released: false }
    }
    const matches = () => gesture?.node === node && gesture.control === control &&
      gesture.revision === revision && allowed(action)

    const pointerdown = (event: globalThis.PointerEvent) => {
      blockClick = true
      if (!event.isPrimary || event.button !== 0) return interrupt()
      begin(event.pointerId, null, event.clientX, event.clientY)
    }
    const pointermove = (event: globalThis.PointerEvent) => {
      if (gesture?.node === node && gesture.pointer === event.pointerId &&
        Math.hypot(event.clientX - gesture.x, event.clientY - gesture.y) > 8) interrupt()
    }
    const pointerup = (event: globalThis.PointerEvent) => {
      if (!matches() || gesture?.pointer !== event.pointerId) return
      const rect = node.getBoundingClientRect()
      if (event.clientX < rect.left || event.clientX > rect.right || event.clientY < rect.top || event.clientY > rect.bottom) {
        interrupt()
        return
      }
      if (gesture) gesture.released = true
    }
    const click = (event: globalThis.MouseEvent) => {
      const validPointer = matches() && gesture?.pointer !== null && gesture?.released
      const assistive = event.detail === 0 && !blockClick && gesture === null
      gesture = null
      blockClick = false
      if (validPointer || assistive) run(action)
    }
    const keydown = (event: globalThis.KeyboardEvent) => {
      if (event.key === 'Escape') return interrupt()
      if (event.key !== 'Enter' && event.key !== ' ') return
      event.preventDefault()
      blockClick = true
      if (event.repeat || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) {
        gesture = null
        return
      }
      begin(null, event.key)
    }
    const keyup = (event: globalThis.KeyboardEvent) => {
      if (event.key !== 'Enter' && event.key !== ' ') return
      event.preventDefault()
      const valid = matches() && gesture?.key === event.key
      gesture = null
      blockClick = false
      if (valid) run(action)
    }
    const blur = () => {
      // Focus leaves Cancel when a tap on Confirm is already in progress.
      // Only invalidate a press owned by the button losing focus.
      if (gesture?.node === node) gesture = null
      blockClick = false
    }
    const cancel = () => interrupt()
    const leave = () => { if (gesture?.node === node && gesture.pointer !== null && !gesture.released) interrupt() }
    node.addEventListener('pointerdown', pointerdown)
    node.addEventListener('pointermove', pointermove, { passive: true })
    node.addEventListener('pointerup', pointerup)
    node.addEventListener('pointercancel', cancel, { passive: true })
    node.addEventListener('pointerleave', leave, { passive: true })
    node.addEventListener('click', click)
    node.addEventListener('keydown', keydown)
    node.addEventListener('keyup', keyup)
    node.addEventListener('blur', blur)
    return { destroy() {
      node.removeEventListener('pointerdown', pointerdown)
      node.removeEventListener('pointermove', pointermove)
      node.removeEventListener('pointerup', pointerup)
      node.removeEventListener('pointercancel', cancel)
      node.removeEventListener('pointerleave', leave)
      node.removeEventListener('click', click)
      node.removeEventListener('keydown', keydown)
      node.removeEventListener('keyup', keyup)
      node.removeEventListener('blur', blur)
    } }
  }

  $effect(() => {
    const doc = row.ownerDocument
    const win = doc.defaultView
    const visibility = () => { if (doc.hidden) interrupt() }
    doc.addEventListener('scroll', interrupt, { capture: true, passive: true })
    win?.addEventListener('wheel', interrupt, { capture: true, passive: true })
    doc.addEventListener('visibilitychange', visibility)
    win?.addEventListener('blur', interrupt)
    win?.addEventListener('pagehide', interrupt)
    return () => {
      doc.removeEventListener('scroll', interrupt, true)
      win?.removeEventListener('wheel', interrupt, true)
      doc.removeEventListener('visibilitychange', visibility)
      win?.removeEventListener('blur', interrupt)
      win?.removeEventListener('pagehide', interrupt)
    }
  })

  function focusout(event: globalThis.FocusEvent) {
    if (transferringFocus && !event.relatedTarget) return
    if (!event.relatedTarget || !row.contains(event.relatedTarget as globalThis.Node)) interrupt()
  }
</script>

<section
  bind:this={row}
  class="actions"
  data-testid={kind + '-actions'}
  data-status={view.status}
  aria-label={label + ' controls'}
  aria-busy={view.status === 'pending'}
  onfocusout={focusout}
>
  <div class="feedback" role="status" aria-live="polite" aria-atomic="true" data-testid={kind + '-status'}
    data-status={view.status} data-outcome={view.outcome ?? undefined} data-waiting={view.waiting ?? undefined}>
    <span class="message">{view.status === 'armed'
      ? view.intentLabel + (kind === 'lock' ? ' this door?' : ' this garage door?')
      : view.note || 'A second tap will be required.'}</span>
  </div>
  <!-- Stable positions keep a repeated tap away from the separate confirm. -->
  <div class="buttons">
    <button type="button" class="intent" use:guard={'intent'} data-testid={kind + '-intent'} disabled={!view.canIntent}
      aria-label={view.intentLabel + ' ' + label}>{view.intentLabel}</button>
    <button bind:this={cancelButton} type="button" class="cancel" use:guard={'cancel'} data-testid={kind + '-cancel'} disabled={!view.canCancel}>Cancel</button>
    <button type="button" class="confirm" use:guard={'confirm'} data-testid={kind + '-confirm'} disabled={!view.canConfirm}
      aria-label={view.confirmLabel + ' ' + label}>{view.confirmLabel}</button>
  </div>
</section>

<style>
  .actions {
    min-width: 0;
    padding-top: 16px;
    border-top: 1px solid var(--line);
    color: var(--ink);
    touch-action: pan-y;
  }
  .feedback { display: flex; flex-wrap: wrap; align-items: baseline; gap: 4px 12px; margin-bottom: 12px; }
  .message { color: var(--muted); font: var(--detail); overflow-wrap: anywhere; }
  .buttons { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }
  .intent, .cancel { grid-area: 1 / 1; }
  .confirm { grid-area: 1 / 2; }
  .actions[data-status='armed'] .intent,
  .actions:not([data-status='armed']) :is(.confirm, .cancel) { visibility: hidden; }
  button {
    text-align: center;
    min-width: 48px;
    min-height: 56px;
    padding: 10px 8px;
    border: 1px solid var(--line);
    border-radius: var(--control);
    background: var(--surface);
    color: var(--ink);
    font: var(--label);
    line-height: 1.25;
    overflow-wrap: anywhere;
    white-space: normal;
    touch-action: pan-y;
    cursor: pointer;
  }
  .intent { border-color: var(--primary); color: var(--primary); }
  .confirm { border-color: var(--primary); background: var(--primary); color: var(--on-primary); }
  button:disabled { border-color: var(--line); background: var(--high); color: var(--muted); cursor: default; }
  button:focus-visible { outline: 3px solid var(--primary); outline-offset: 3px; }
  button:active:enabled { outline: 2px solid var(--ink); outline-offset: -4px; }
  .actions[data-status='armed'] .message { color: var(--on-attention); background: var(--attention); border-radius: 4px; padding: 3px 7px; }
  .actions[data-status='failed'] .message,
  .actions[data-status='fault'] .message { color: var(--on-error); background: var(--error); border-radius: 4px; padding: 3px 7px; }
  .actions[data-status='confirmed'] .message { color: var(--primary); }
</style>
