<script lang="ts">
  import {
    BLANK_VIEW, UNIT_LABELS, buttonsOf, createShades, isGranted,
    type ShadeSession, type Shades, type ShadesView, type Unit,
  } from '../shades/shades.ts'

  // Offline companion to DeviceDetail. The caller owns the reading and heading.
  let { session, capabilities, unit }: {
    session: ShadeSession; capabilities: readonly string[]; unit: Unit
  } = $props()

  interface Binding {
    session: ShadeSession
    source: readonly string[]
    grants: readonly string[]
    unit: Unit
    controller: Shades
    revision: number
    alive: boolean
  }
  interface Gesture {
    target: globalThis.EventTarget | null
    kind: 'pointer' | 'key'
    pointer?: number
    key?: string
    x: number
    y: number
    released: boolean
    invoke: (() => void) | null
  }

  let binding: Binding | null = null
  let gesture: Gesture | null = null
  let heldKey: string | null = null
  let view = $state.raw<ShadesView>(BLANK_VIEW)
  const shade = $derived(view[unit])
  const buttons = $derived(buttonsOf(unit).filter(button => isGranted(button.actionId, capabilities)))

  // Keep the canceled gesture until its release/click. A late event must never
  // turn into a fresh press just because the controls have become ready again.
  function cancel() {
    if (gesture) gesture.invoke = null
  }

  function cancelFrom(event: globalThis.Event) {
    // A new button's pointer-down can precede the previous button's blur.
    if (gesture?.target === event.currentTarget) cancel()
  }

  function leaveWindow() {
    cancel()
    heldKey = null
  }

  function releaseElsewhere(event: globalThis.KeyboardEvent) {
    if (heldKey === event.key) {
      heldKey = null
      cancel()
    }
  }

  $effect(() => {
    const next: Binding = {
      session, source: capabilities, grants: [...capabilities], unit,
      controller: createShades(session, [...capabilities]), revision: 0, alive: true,
    }
    cancel()
    binding = next
    const stop = next.controller.view.subscribe(value => {
      next.revision += 1
      cancel()
      view = value
    })
    return () => {
      next.alive = false
      cancel()
      stop()
      next.controller.destroy()
      if (binding === next) binding = null
    }
  })

  $effect(() => {
    globalThis.window.addEventListener('scroll', cancel, true)
    globalThis.window.addEventListener('wheel', cancel, { passive: true })
    globalThis.window.addEventListener('blur', leaveWindow)
    globalThis.window.addEventListener('keyup', releaseElsewhere)
    return () => {
      globalThis.window.removeEventListener('scroll', cancel, true)
      globalThis.window.removeEventListener('wheel', cancel)
      globalThis.window.removeEventListener('blur', leaveWindow)
      globalThis.window.removeEventListener('keyup', releaseElsewhere)
    }
  })

  function current(owner: Binding): boolean {
    return owner.alive && binding === owner && owner.session === session && owner.unit === unit
      && owner.source === capabilities && owner.grants.length === capabilities.length
      && owner.grants.every((grant, index) => grant === capabilities[index])
  }

  function handle(id: string): (() => void) | null {
    const owner = binding
    if (!owner || !current(owner) || !view[unit].enabled.includes(id)) return null
    const revision = owner.revision
    return () => {
      if (current(owner) && owner.revision === revision) owner.controller.press(id)
    }
  }

  function pointerDown(event: globalThis.PointerEvent, id: string) {
    if (!event.isPrimary || event.button !== 0 || heldKey !== null) { cancel(); return }
    gesture = {
      target: event.currentTarget, kind: 'pointer', pointer: event.pointerId,
      x: event.clientX, y: event.clientY, released: false, invoke: handle(id),
    }
  }

  function pointerMove(event: globalThis.PointerEvent) {
    if (gesture?.kind === 'pointer' && gesture.pointer === event.pointerId
      && Math.hypot(event.clientX - gesture.x, event.clientY - gesture.y) > 10) cancel()
  }

  function pointerUp(event: globalThis.PointerEvent) {
    pointerMove(event)
    if (gesture?.kind === 'pointer' && gesture.pointer === event.pointerId
      && gesture.target === event.currentTarget) gesture.released = true
  }

  function keyDown(event: globalThis.KeyboardEvent, id: string) {
    if (event.key === 'Escape') { cancel(); return }
    if (event.key !== 'Enter' && event.key !== ' ') return
    event.preventDefault()
    if (event.repeat || heldKey !== null) { cancel(); return }
    heldKey = event.key
    gesture = {
      target: event.currentTarget, kind: 'key', key: event.key,
      x: 0, y: 0, released: false, invoke: handle(id),
    }
  }

  function keyUp(event: globalThis.KeyboardEvent) {
    if (event.key !== 'Enter' && event.key !== ' ') return
    event.preventDefault()
    if (heldKey !== event.key) return
    heldKey = null
    if (gesture?.kind !== 'key' || gesture.key !== event.key || gesture.target !== event.currentTarget) return
    const invoke = gesture.invoke
    // Both key events suppress native activation. The next independent
    // assistive click must not be swallowed by a completed keyboard gesture.
    gesture = null
    invoke?.()
  }

  function click(event: globalThis.MouseEvent, id: string) {
    if (heldKey !== null) return
    const press = gesture
    gesture = null
    if (press) {
      if (press.kind === 'pointer' && press.released && press.target === event.currentTarget) press.invoke?.()
      return
    }
    // Assistive activation has no preceding pointer or keyboard gesture.
    if (event.detail === 0) handle(id)?.()
  }
</script>

{#if buttons.length > 0}
  <div class="shade-actions" role="group" aria-label={`${UNIT_LABELS[unit]} controls`} data-testid="shade-actions">
    <div class="actions">
      {#each buttons as button (button.id)}
        <button
          type="button"
          data-testid={button.id}
          disabled={!shade.enabled.includes(button.id)}
          aria-busy={shade.status === 'pending' && shade.action === button.id ? true : undefined}
          onpointerdown={event => pointerDown(event, button.id)}
          onpointermove={pointerMove}
          onpointerup={pointerUp}
          onpointerleave={event => { if (!gesture?.released) cancelFrom(event) }}
          onpointercancel={cancelFrom}
          onblur={cancelFrom}
          oncontextmenu={cancelFrom}
          onkeydown={event => keyDown(event, button.id)}
          onkeyup={keyUp}
          onclick={event => click(event, button.id)}
        >
          <svg viewBox="0 0 24 24" aria-hidden="true">
            {#if button.id.endsWith('-tilt')}
              <path d="m5 7 14-3M5 12l14-3M5 17l14-3M5 22l14-3" />
            {:else if button.id.endsWith('-open')}
              <path d="M5 19h14M12 15V4m-5 5 5-5 5 5" />
            {:else}
              <path d="M5 20h14M12 3v12m-5-5 5 5 5-5" />
            {/if}
          </svg>
          <span>{button.label}</span>
        </button>
      {/each}
    </div>
    <p
      class="status"
      data-testid={`${unit}-status`}
      data-status={shade.status}
      data-state={shade.reading ?? undefined}
      data-reason={shade.reason ?? undefined}
      data-action={shade.action ?? undefined}
      role="status"
      aria-live="polite"
      aria-atomic="true"
    ><span class="note">{shade.note}</span></p>
  </div>
{/if}

<style>
  .shade-actions { display: grid; gap: 8px; min-width: 0; width: 100%; color: var(--ink); }
  .actions { display: grid; grid-auto-flow: column; grid-auto-columns: minmax(0, 1fr); gap: 10px; }
  button { display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 7px; box-sizing: border-box; min-width: 48px; min-height: 80px; padding: 11px 8px; border: 1px solid var(--line); border-radius: 16px; background: var(--high); color: var(--ink); font: inherit; font-size: 16px; font-weight: 500; line-height: 1.25; text-align: center; touch-action: pan-y; cursor: pointer; transition: background .12s, border-color .12s, transform .12s; }
  button svg { flex: none; width: 24px; height: 24px; fill: none; stroke: currentColor; stroke-width: 1.7; stroke-linecap: round; stroke-linejoin: round; }
  button span { overflow-wrap: anywhere; }
  button:enabled:active { transform: translateY(1px); border-color: var(--primary); background: var(--selected); color: var(--on-selected); }
  button:focus-visible { outline: 3px solid var(--primary); outline-offset: 3px; }
  button:disabled { color: var(--muted); background: var(--canvas); cursor: default; }
  button[aria-busy='true'] { border-color: var(--attention); background: color-mix(in srgb, var(--attention) 16%, var(--surface)); }
  .status { min-height: 22px; margin: 0; font-size: 15px; line-height: 1.45; color: var(--muted); overflow-wrap: anywhere; }
  .status[data-status='fault'] .note { color: var(--on-error); background: var(--error); border-radius: 5px; padding: 2px 6px; }
  .status[data-status='unconfirmed'] .note { color: var(--on-attention); background: var(--attention); border-radius: 5px; padding: 2px 6px; }
  @media (prefers-reduced-motion: reduce) { button { transition: none; } }
</style>
