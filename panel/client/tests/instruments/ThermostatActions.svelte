<script lang="ts">
  import { heldPress } from '../held-press.ts'
  import {
    BLANK_VIEW, MODE_LABELS, SETPOINTS, createClimateActions, formatDegrees, isGranted, setpointOf,
    type ClimateActions, type ClimateSession, type Mode, type Zone, type ZonesView,
  } from '../climate-actions/climate-actions.ts'

  // Isolated instrument study: the caller supplies the session and exact grants.
  let { session, capabilities, zone, step = 1 }: { session: ClimateSession; capabilities: readonly string[]; zone: Zone; step?: 1 | 0.5 } = $props()
  const modes: readonly Mode[] = ['heat', 'cool', 'auto', 'off']
  let actions: ClimateActions | null = null
  let view = $state.raw<ZonesView>(BLANK_VIEW)
  const zoneView = $derived(view[zone])
  const reading = $derived(zoneView.reading)
  const hasMode = $derived(isGranted(`zone${zone}.mode`, capabilities))
  const hasSet = $derived(isGranted(`zone${zone}.set`, capabilities))
  const targets = $derived(SETPOINTS.filter((point) => setpointOf(reading, point.side) !== null))

  $effect(() => {
    const next = createClimateActions(session, capabilities, step)
    const stop = next.view.subscribe((value) => (view = value))
    actions = next
    return () => {
      stop()
      next.destroy()
      if (actions === next) actions = null
    }
  })

  let gesture: { id: string; pointer: number; x: number; y: number } | null = null

  let heldSpace: string | null = null
  function interrupt() {
    if (gesture) cancel(gesture.id)
    if (heldSpace) cancel(heldSpace)
  }
  $effect(() => {
    const host = globalThis.window
    host.addEventListener('blur', interrupt)
    host.addEventListener('wheel', interrupt, { passive: true })
    host.addEventListener('scroll', interrupt, true)
    return () => {
      host.removeEventListener('blur', interrupt)
      host.removeEventListener('wheel', interrupt)
      host.removeEventListener('scroll', interrupt, true)
    }
  })

  function start(event: globalThis.PointerEvent, id: string) {
    if (!event.isPrimary || event.button !== 0) return
    actions?.hold(id, 'pointer')
    gesture = { id, pointer: event.pointerId, x: event.clientX, y: event.clientY }
  }

  function move(event: globalThis.PointerEvent, id: string) {
    if (gesture?.id !== id || gesture.pointer !== event.pointerId) return
    if (Math.hypot(event.clientX - gesture.x, event.clientY - gesture.y) > 10) cancel(id)
  }

  function cancel(id: string) {
    actions?.cancel(id, 'pointer')
    actions?.cancel(id, 'space')
    if (heldSpace === id) heldSpace = null
    if (gesture?.id === id) gesture = null
  }

  function keydown(event: globalThis.KeyboardEvent, id: string) {
    if (event.key === 'Escape') { cancel(id); return }
    if (event.key === 'Enter' && event.repeat) event.preventDefault()
    if (event.key !== ' ') return
    event.preventDefault()
    if (!event.repeat) { heldSpace = id; actions?.hold(id, 'space') }
  }

  function keyup(event: globalThis.KeyboardEvent, id: string) {
    if (event.key !== ' ') return
    event.preventDefault()
    if (heldSpace !== id) return
    heldSpace = null
    actions?.press(id, 'space')
  }

  function activate(event: globalThis.MouseEvent, id: string) {
    actions?.press(id, event.detail ? 'pointer' : undefined)
    if (gesture?.id === id) gesture = null
  }
</script>

{#snippet icon(mode: Mode)}
  <svg viewBox="0 0 24 24" aria-hidden="true">
    {#if mode === 'heat'}
      <path d="M13.5 3c.5 4-3.5 5-3.5 8 0 1 .5 2 1.5 2.5C9 14 8 12.5 8 11c-2 2-3 4-2 6.5a6.5 6.5 0 0 0 12-1C19 12 16 8 13.5 3Z" />
    {:else if mode === 'cool'}
      <path d="M12 3v18M4.2 7.5l15.6 9M4.2 16.5l15.6-9M9 5l3 3 3-3M9 19l3-3 3 3M4.5 11l4-1-1-4M16.5 18l-1-4 4-1M4.5 13l4 1-1 4M16.5 6l-1 4 4 1" />
    {:else if mode === 'auto'}
      <path d="M19 9a7.5 7.5 0 0 0-13-3L3 9m0-5v5h5M5 15a7.5 7.5 0 0 0 13 3l3-3m0 5v-5h-5" />
    {:else}
      <path d="M12 3v9M7 6a8 8 0 1 0 10 0" />
    {/if}
  </svg>
{/snippet}

{#snippet control(id: string, label: string, mode?: Mode, direction?: 'down' | 'up')}
  <button
    use:heldPress
    type="button"
    data-testid={id}
    data-mode={mode}
    class:step={!!direction}
    aria-label={label}
    aria-pressed={mode ? reading?.mode === mode : undefined}
    aria-busy={zoneView.status === 'pending' && zoneView.action === id ? true : undefined}
    disabled={!zoneView.enabled.includes(id)}
    onpointerdown={(event) => start(event, id)}
    onpointermove={(event) => move(event, id)}
    onpointercancel={() => cancel(id)}
    onblur={() => cancel(id)}
    onkeydown={(event) => keydown(event, id)}
    onkeyup={(event) => keyup(event, id)}
    onclick={(event) => activate(event, id)}
  >
    {#if mode}
      {@render icon(mode)}<span>{MODE_LABELS[mode]}</span>
    {:else}
      <svg viewBox="0 0 24 24" aria-hidden="true"><path d={direction === 'up' ? 'M5 12h14M12 5v14' : 'M5 12h14'} /></svg>
    {/if}
  </button>
{/snippet}

{#if hasMode || hasSet}
  <section class="thermostat-actions" data-testid="thermostat-actions" data-zone={zone} data-mode={reading?.mode} aria-label={`Zone ${zone} thermostat controls`}>
    {#if hasMode}
      <div class="modes" role="group" aria-label="Thermostat mode">
        {#each modes as mode (mode)}
          {@render control(`zone${zone}-${mode}`, MODE_LABELS[mode], mode)}
        {/each}
      </div>
    {/if}

    {#if targets.length > 0}
      <div class="targets" class:range={reading?.mode === 'auto'}>
        {#each targets as point (point.side)}
          {@const value = setpointOf(reading, point.side)}
          <div class="target" class:readonly={!hasSet} data-side={point.side}>
            {#if hasSet}{@render control(`zone${zone}-${point.down}`, `${point.label} down`, undefined, 'down')}{/if}
            <div class="target-value">
              <span class="target-label">{point.side === 'low' ? 'Heat to' : point.side === 'high' ? 'Cool to' : reading?.mode === 'heat' ? 'Heat to' : 'Cool to'}</span>
              <strong data-testid={`zone${zone}-${point.side}`}>{value === null ? '—' : formatDegrees(value)}</strong>
            </div>
            {#if hasSet}{@render control(`zone${zone}-${point.up}`, `${point.label} up`, undefined, 'up')}{/if}
          </div>
        {/each}
      </div>
    {:else}
      <div class="empty-target"><span>{reading?.mode === 'off' ? 'System is off' : 'Target unavailable'}</span><span>{reading?.mode === 'off' ? hasMode ? 'Choose a mode to set a temperature.' : 'Temperature adjustment is unavailable while off.' : 'Waiting for a valid reading.'}</span></div>
    {/if}

    <p
      class="status"
      data-testid={`zone${zone}-status`}
      data-status={zoneView.status}
      data-mode={reading?.mode}
      data-reason={zoneView.reason ?? undefined}
      data-action={zoneView.action ?? undefined}
      role="status"
      aria-live="polite"
      aria-atomic="true"
    >
      <span class="status-dot" aria-hidden="true"></span>
      <span class="note">{zoneView.status === 'pending' ? `${zoneView.note} · Waiting for confirmation` : zoneView.note || (zoneView.status === 'unavailable' ? 'Unavailable' : 'Reported temperature · °F')}</span>
    </p>
  </section>
{/if}

<style>
  .thermostat-actions { display: grid; align-content: start; gap: 12px; width: 100%; min-width: 0; color: var(--ink); font-family: var(--font); }
  .modes { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 6px; padding: 5px; border: 1px solid var(--line); border-radius: var(--card); background: var(--canvas); }
  button { display: flex; align-items: center; justify-content: center; gap: 6px; min-width: 48px; min-height: 56px; padding: 8px 5px; border: 1px solid transparent; border-radius: var(--control); background: transparent; color: var(--ink); font: 500 16px/1.2 var(--font); cursor: pointer; touch-action: pan-y; -webkit-tap-highlight-color: transparent; }
  svg { flex: none; width: 21px; height: 21px; fill: none; stroke: currentColor; stroke-width: 1.7; stroke-linecap: round; stroke-linejoin: round; }
  button:disabled { color: var(--muted); cursor: default; }
  button[aria-pressed='true'] { color: var(--on-selected); background: var(--selected); border-color: var(--primary); }
  button[data-mode='heat'][aria-pressed='true'] { color: var(--on-attention); background: var(--attention); border-color: var(--on-attention); }
  button[data-mode='cool'][aria-pressed='true'] { color: var(--climate-cool-ink, light-dark(#124d83, #bee1ff)); background: var(--climate-cool-surface, light-dark(#d8ecff, #204567)); border-color: var(--climate-cool-line, light-dark(#3379b9, #7cbeef)); }
  button:focus-visible { outline: 3px solid var(--primary); outline-offset: 3px; }
  button:not(:disabled):active { transform: scale(.96); background: var(--high); }
  .targets { display: grid; grid-template-columns: minmax(0, 1fr); gap: 10px; }
  .targets.range { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .target { display: grid; grid-template-columns: 52px minmax(0, 1fr) 52px; align-items: center; gap: 4px; min-width: 0; padding: 10px 6px; border: 1px solid var(--line); border-radius: var(--card); background: var(--canvas); }
  .target.readonly { grid-template-columns: minmax(0, 1fr); }
  .step { min-height: 52px; width: 52px; padding: 8px; background: var(--surface); border-color: var(--line); }
  .step:disabled { background: transparent; border-style: dashed; }
  .step svg { width: 24px; height: 24px; }
  .target-value { display: flex; flex-direction: column; align-items: center; gap: 3px; min-width: 0; text-align: center; }
  .target-label { color: var(--muted); font-size: 14px; line-height: 1.25; }
  strong { font-size: 36px; font-weight: 500; line-height: 1; letter-spacing: -.04em; font-variant-numeric: tabular-nums; }
  .target[data-side='low'] strong { color: var(--on-attention); }
  .target[data-side='high'] strong { color: var(--climate-cool-ink, light-dark(#124d83, #bee1ff)); }
  .empty-target { display: flex; flex-direction: column; justify-content: center; gap: 4px; min-height: 78px; padding: 12px 16px; border: 1px solid var(--line); border-radius: var(--card); background: var(--canvas); }
  .empty-target > span:first-child { font-size: 19px; font-weight: 500; }
  .empty-target > span:last-child { color: var(--muted); font-size: 14px; line-height: 1.3; }
  .status { display: flex; align-items: center; gap: 7px; margin: 0; min-height: 20px; color: var(--muted); font-size: 13px; line-height: 1.3; overflow-wrap: anywhere; }
  .status-dot { flex: none; width: 6px; height: 6px; border-radius: 50%; background: currentColor; }
  .status[data-status='pending'] { color: var(--on-attention); }
  .status[data-status='fault'] { padding: 7px 10px; border-radius: var(--control); color: var(--on-error); background: var(--error); }
  @media (max-height: 780px) {
    .thermostat-actions { gap: 8px; }
    .modes { padding: 3px; gap: 4px; }
    button { min-height: 48px; }
    .target { padding: 6px; grid-template-columns: 48px minmax(0, 1fr) 48px; }
    .step { width: 48px; min-height: 48px; }
    strong { font-size: 32px; }
    .empty-target { min-height: 66px; }
  }
  @media (prefers-reduced-motion: no-preference) { button { transition: transform var(--press, 90ms); } }
</style>
