<script lang="ts">
  import type { Snippet } from 'svelte'
  import { brightnessPercent, describe, type Entry } from '../core/view-model.ts'
  import { type DeviceControls } from '../core/device-controls.ts'
  import Icon from '../shell/Icon.svelte'
  import { now } from '../shell/runtime.ts'

  let { entry, controls, adjustments }: { entry: Entry; controls?: DeviceControls; adjustments?: Snippet } = $props()

  const reading = $derived(describe(entry, $now))
  const available = $derived(reading.tone !== 'na')
  const stateLabel = $derived(entry.kind === 'scene' && available ? 'Available' : entry.kind === 'climate' && available ? words(entry.state ?? '') : reading.value)
  const garage = $derived(entry.kind === 'cover' && ['garage', 'gate'].includes(String(entry.attributes.device_class)))
  const isOn = $derived(available && entry.state === 'on')
  const power = $derived(controls?.power(entry))
  const level = $derived(controls?.level(entry))
  const kind = $derived(({ light: 'Light', fan: 'Fan', switch: 'Switch', cover: entry.attributes.device_class === 'gate' ? 'Gate' : garage ? 'Garage door' : 'Shade', climate: 'Thermostat', lock: 'Lock', scene: 'Scene' } as Record<string, string>)[entry.kind] ?? 'Device')
  const icon = $derived(({ light: 'lights', fan: 'fans', switch: 'switches', cover: 'covers', climate: 'climate', lock: 'locks', scene: 'scenes' } as Record<string, string>)[entry.kind] ?? 'sensors')

  function words(value: string): string {
    const text = value.replaceAll('_', ' ')
    return text ? text[0].toUpperCase() + text.slice(1) : 'Not reported'
  }

  function number(name: string, min = -1000, max = 1000): number | null {
    if (!available) return null
    const raw = entry.attributes[name]
    const value = typeof raw === 'number' ? raw : typeof raw === 'string' && /^-?\d+(\.\d+)?$/.test(raw.trim()) ? Number(raw) : NaN
    return Number.isFinite(value) && value >= min && value <= max ? value : null
  }

  function text(name: string): string | null {
    const raw = entry.attributes[name]
    return available && typeof raw === 'string' && raw.trim() ? raw : null
  }

  function percent(value: number | null): string { return value === null ? 'Not reported' : `${Math.round(value)}%` }
  function degrees(value: number | null): string { return value === null ? 'Not reported' : `${Number(value.toFixed(1))}°` }

  const brightness = $derived.by(() => {
    const value = number('brightness', 0, 255)
    return value === null ? null : brightnessPercent(value)
  })
  const speed = $derived(number('percentage', 0, 100))
  const position = $derived(number('current_position', 0, 100))
  const current = $derived(number('current_temperature', -76, 212))
  const target = $derived(number('temperature', -76, 212))
  const low = $derived(number('target_temp_low', -76, 212))
  const high = $derived(number('target_temp_high', -76, 212))
  const targetRange = $derived(low !== null && high !== null && low <= high && (entry.state === 'auto' || entry.state === 'heat_cool'))
  const humidity = $derived(number('current_humidity', 0, 100) ?? number('humidity', 0, 100))
  const activity = $derived(text('hvac_action'))
  const reportedLevel = $derived(entry.kind === 'light' ? brightness : speed)
  const levelLabel = $derived(entry.kind === 'light' ? 'Brightness' : 'Fan speed')

  // A draft belongs to one authoritative reading. Any permission, state or reading
  // change cancels it. Only a completed pointer/key gesture may submit once.
  interface Draft { key: string; state: string | null; source: number; value: number; pointer: number | null; invoke: (value: number) => void }
  let draft = $state<Draft | null>(null)
  const shownLevel = $derived(draft?.key === entry.key ? draft.value : isOn ? reportedLevel : available && entry.state === 'off' ? 0 : null)
  const levelReading = $derived(draft ? percent(shownLevel) : !available || entry.state === 'off' ? stateLabel : percent(shownLevel))
  const canAdjust = $derived(available && !!level?.enabled && !level.pending)
  const levelPending = $derived(!!level?.pending)

  $effect(() => {
    if (draft && (!canAdjust || draft.key !== entry.key || draft.state !== entry.state || draft.source !== level?.value)) draft = null
  })

  function start(pointer: number | null) {
    if (!canAdjust || !level) return
    draft = { key: entry.key, state: entry.state, source: level.value, value: level.value, pointer, invoke: level.invoke }
  }

  function preview(event: globalThis.Event) {
    if (!draft || !canAdjust) return
    const value = Number((event.currentTarget as globalThis.HTMLInputElement).value)
    if (Number.isFinite(value)) draft = { ...draft, value: Math.max(1, Math.min(100, Math.round(value))) }
  }

  function commit(pointer: number | null) {
    const edit = draft
    draft = null
    const action = level
    if (!edit || edit.pointer !== pointer || !available || !action?.enabled || action.pending || edit.key !== entry.key || edit.state !== entry.state || edit.source !== action.value || edit.value === edit.source) return
    edit.invoke(edit.value)
  }

  function pointerStart(event: globalThis.PointerEvent) {
    if (event.button !== 0 || !event.isPrimary) return
    start(event.pointerId)
    if (draft) (event.currentTarget as globalThis.HTMLInputElement).setPointerCapture(event.pointerId)
  }

  function pointerEnd(event: globalThis.PointerEvent) {
    if (draft?.pointer !== event.pointerId) return
    preview(event)
    commit(event.pointerId)
  }

  function keyStart(event: globalThis.KeyboardEvent) {
    if (event.key === 'Escape') { draft = null; return }
    if (['ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight', 'Home', 'End', 'PageUp', 'PageDown'].includes(event.key) && !draft) start(null)
  }

  function keyEnd(event: globalThis.KeyboardEvent) {
    if (['ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight', 'Home', 'End', 'PageUp', 'PageDown'].includes(event.key)) {
      preview(event)
      commit(null)
    }
  }

  // Capture the original capability. A release after state/grant changes cannot
  // acquire a new handle, and scrolling or a repeated key never submits again.
  let pressed: (() => void) | undefined
  let captured = false
  let pressing: globalThis.EventTarget | null = null
  let gesture: { x: number; y: number; pointer: number } | undefined
  function capture(event: globalThis.Event, action: (() => void) | undefined) {
    pressing = event.currentTarget; captured = true; pressed = action
  }
  function cancel(event: globalThis.Event) {
    // Pointer-down on the next button precedes blur on the old one.
    if (pressing !== event.currentTarget) return
    captured = true; pressed = undefined; gesture = undefined
  }
  function press(event: globalThis.PointerEvent, action: (() => void) | undefined) {
    if (event.button !== 0 || !event.isPrimary) return
    capture(event, action)
    gesture = { x: event.clientX, y: event.clientY, pointer: event.pointerId }
  }
  function move(event: globalThis.PointerEvent) {
    if (gesture?.pointer === event.pointerId && Math.hypot(event.clientX - gesture.x, event.clientY - gesture.y) > 10) cancel(event)
  }
  function keyPress(event: globalThis.KeyboardEvent, action: (() => void) | undefined) {
    if (event.key === 'Escape') { cancel(event); return }
    if (event.key !== 'Enter' && event.key !== ' ') return
    if (event.repeat) event.preventDefault()
    else capture(event, action)
  }
  function invoke(event: globalThis.MouseEvent, fallback: (() => void) | undefined) {
    const action = captured && pressing === event.currentTarget ? pressed : fallback
    captured = false; pressed = undefined; gesture = undefined; pressing = null
    action?.()
  }
  function step(delta: number): (() => void) | undefined {
    if (!canAdjust || !level) return
    const action = level
    const value = Math.max(1, Math.min(100, action.value + delta))
    return () => { draft = null; action.invoke(value) }
  }

</script>

<article class="device-focus" data-testid="device-detail" data-kind={entry.kind} data-available={available}>
  <section class="instrument" class:warm={entry.kind === 'light' && isOn} aria-label={`${kind} reading`}>
    {#if entry.kind === 'light'}
      <div class="light-reading">
        <div class="meter-labels" aria-hidden="true"><span>100</span><span>50</span><span>0</span></div>
        <div class="light-meter" class:unreported={shownLevel === null} style:--level={`${shownLevel ?? 0}%`}>
          <div class="light-fill" aria-hidden="true"></div>
          <div class="meter-lines" aria-hidden="true"></div>
          <div class="light-icon" aria-hidden="true"><Icon name="lights" /></div>
          {#if level}
            <input class="vertical-input" data-testid="device-level" type="range" min="1" max="100" step="1" value={shownLevel ?? level.value} disabled={!canAdjust} aria-label={`${entry.label} brightness`} aria-valuetext={levelReading} onpointerdown={pointerStart} oninput={preview} onpointerup={pointerEnd} onpointercancel={() => draft = null} onlostpointercapture={() => draft = null} onkeydown={keyStart} onkeyup={keyEnd} onblur={() => draft = null} />
          {/if}
        </div>
        <div class="meter-caption"><span class="eyebrow">{draft ? 'Preview brightness' : 'Brightness'}</span><strong>{levelReading}</strong></div>
      </div>
    {:else if entry.kind === 'fan'}
      <div class="fan-dial" style:--sweep={`${(shownLevel ?? 0) * 3.6}deg`}>
        <div class="fan-disc"><span class="fan-icon" aria-hidden="true"><Icon name="fans" /></span><strong>{levelReading}</strong><span>{draft ? 'Preview speed' : 'Fan speed'}</span></div>
      </div>
      {#if level}
        <label class="fan-adjust"><span>Fan speed</span><input data-testid="device-level" type="range" min="1" max="100" step="1" value={shownLevel ?? level.value} disabled={!canAdjust} aria-label={`${entry.label} fan speed`} aria-valuetext={levelReading} onpointerdown={pointerStart} oninput={preview} onpointerup={pointerEnd} onpointercancel={() => draft = null} onlostpointercapture={() => draft = null} onkeydown={keyStart} onkeyup={keyEnd} onblur={() => draft = null} /><span class="range-ends"><span>1%</span><span>100%</span></span></label>
      {/if}
    {:else if entry.kind === 'cover'}
      <div class="shade-window" class:garage class:unknown={position === null} aria-hidden="true">
        <div class="window-cross"></div>
        <div class="shade-fabric" style:height={`${position === null ? 0 : 100 - position}%`}></div>
        {#if position === null}<span class="shade-unknown">?</span>{/if}
      </div>
      <div class="instrument-caption"><span class="eyebrow">Reported position</span><strong>{position === null ? 'Not reported' : `${Math.round(position)}% open`}</strong></div>
    {:else if entry.kind === 'climate'}
      <div class="thermostat">
        <span class="eyebrow">Current temperature</span><strong class:missing={current === null}>{degrees(current)}</strong>
        <span class="climate-activity">{activity ? words(activity) : stateLabel}</span>
      </div>
    {:else}
      <div class="state-emblem" class:active={isOn && entry.kind !== 'scene'} aria-hidden="true"><Icon name={icon} /></div>
    {/if}
  </section>

  <section class="device-information" aria-label="Device details">
    <div class="device-heading"><span class="eyebrow">{kind}</span><h2>{entry.label}</h2><p class="state-tag" class:unavailable={!available}><span aria-hidden="true"></span>{stateLabel}</p></div>

    {#if adjustments}
      {@render adjustments()}
    {:else if entry.kind === 'climate'}
      <div class="target-card"><span class="eyebrow">{targetRange && target === null ? 'Target range' : 'Target temperature'}</span><strong>{target !== null ? degrees(target) : targetRange ? `${degrees(low)} – ${degrees(high)}` : 'Not reported'}</strong><span class="target-note">{available ? `Mode · ${stateLabel}` : stateLabel}</span></div>
    {/if}

    {#if power}
      <button class="power-control" data-testid="device-power" class:on={isOn} type="button" disabled={!available || !power.enabled || power.pending} aria-label={`${isOn ? 'Turn off' : 'Turn on'} ${entry.label}`} aria-busy={power.pending} onpointerdown={event => press(event, power?.enabled && !power.pending ? power.invoke : undefined)} onpointermove={move} onpointercancel={cancel} onblur={cancel} onkeydown={event => keyPress(event, power?.enabled && !power.pending ? power.invoke : undefined)} onclick={event => invoke(event, power?.enabled && !power.pending ? power.invoke : undefined)}><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3v9M7 6a8 8 0 1 0 10 0"/></svg><span>{power.pending ? 'Updating…' : isOn ? 'Turn off' : 'Turn on'}</span></button>
    {/if}

    {#if level}
      <div class="level-steps" aria-label={`${levelLabel} adjustments`}>
        {#each [-5, 5] as delta (delta)}
          <button type="button" disabled={!canAdjust || (delta < 0 ? level.value <= 1 : level.value >= 100)} aria-label={`${delta < 0 ? 'Decrease' : 'Increase'} ${entry.label} ${levelLabel.toLowerCase()} by 5 percent`} onpointerdown={event => press(event, step(delta))} onpointermove={move} onpointercancel={cancel} onblur={cancel} onkeydown={event => keyPress(event, step(delta))} onclick={event => invoke(event, step(delta))}>{delta < 0 ? '−5%' : '+5%'}</button>
        {/each}
      </div>
    {/if}

    {#if levelPending}<p class="control-feedback" role="status">Updating {levelLabel.toLowerCase()}…</p>{:else if draft}<p class="control-feedback">Release to set {levelLabel.toLowerCase()}.</p>{/if}
    {#if power?.note || level?.note}<p class="control-note" role="status">{power?.note || level?.note}</p>{/if}

    {#if !adjustments}
      <dl class="device-facts">
        {#if entry.kind === 'light' || entry.kind === 'fan'}
          {#if available && entry.state === 'off' && reportedLevel !== null}<div><dt>Saved {levelLabel.toLowerCase()}</dt><dd>{percent(reportedLevel)}</dd></div>{/if}
        {:else if entry.kind === 'cover'}
          {#if text('device_class')}<div><dt>Type</dt><dd>{words(text('device_class') ?? '')}</dd></div>{/if}
        {:else if entry.kind === 'climate'}
          <div><dt>Activity</dt><dd>{activity ? words(activity) : 'Not reported'}</dd></div>
          <div><dt>Humidity</dt><dd>{percent(humidity)}</dd></div>
        {:else if text('message')}
          <div><dt>Status</dt><dd>{text('message')}</dd></div>
        {/if}
      </dl>
      {#if !available}<p class="reading-note">A current reading is not available for this device.</p>{/if}
    {/if}
  </section>
</article>

<style>
  .device-focus { display: grid; flex: 1; min-width: 0; width: 100%; box-sizing: border-box; grid-template-columns: minmax(190px, .9fr) minmax(0, 1.1fr); align-items: stretch; gap: 24px; min-height: 0; max-height: 100%; padding: 18px; border: 1px solid var(--line); border-radius: var(--card); background: var(--surface); overflow-y: auto; color: var(--ink); touch-action: pan-y; }
  .instrument { display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 12px; min-width: 0; padding: 16px; border-radius: var(--card); background: var(--canvas); }
  .instrument.warm { background: color-mix(in srgb, var(--attention) 18%, var(--canvas)); }
  .device-information { display: flex; flex-direction: column; justify-content: center; gap: 14px; min-width: 0; }
  .eyebrow { display: block; color: var(--muted); font-size: 15px; line-height: 1.3; }
  h2 { margin: 5px 0 12px; font-size: clamp(24px, 2.5vw, 32px); font-weight: 500; line-height: 1.12; overflow-wrap: anywhere; }
  .state-tag { display: inline-flex; align-items: center; gap: 8px; margin: 0; padding: 6px 12px; border-radius: var(--pill); background: var(--high); color: var(--ink); font-size: 16px; }
  .state-tag > span { width: 7px; height: 7px; background: currentColor; border-radius: 50%; }
  .instrument.warm + .device-information .state-tag { color: light-dark(#794100, #ffd08a); background: color-mix(in srgb, var(--attention) 45%, var(--surface)); }
  .state-tag.unavailable { color: var(--muted); }
  .device-facts { margin: 0; }
  .device-facts:empty { display: none; }
  .device-facts > div { display: flex; justify-content: space-between; gap: 16px; padding: 10px 0; border-top: 1px solid var(--line); }
  dt { color: var(--muted); font-size: 16px; }
  dd { margin: 0; text-align: right; font-size: 17px; overflow-wrap: anywhere; }
  .instrument-caption, .meter-caption { text-align: center; }
  .instrument-caption strong, .meter-caption strong { display: block; margin-top: 4px; font-size: 28px; font-weight: 500; }
  .light-reading { display: grid; grid-template-columns: 24px minmax(90px, 130px); gap: 10px 16px; justify-content: center; width: 100%; }
  .meter-labels { display: flex; flex-direction: column; justify-content: space-between; padding: 5px 0; color: var(--muted); font-size: 14px; text-align: right; }
  .light-meter { position: relative; height: 200px; overflow: hidden; border: 2px solid var(--line); border-radius: 30px; background: var(--high); }
  .light-fill { position: absolute; inset: auto 0 0; height: var(--level); background: linear-gradient(to top, light-dark(#d77a11, #eba145), light-dark(#ffca6a, #ffe4a5)); }
  .meter-lines { position: absolute; inset: 8px 14px; background: repeating-linear-gradient(to top, transparent 0, transparent calc(10% - 1px), #10182833 calc(10% - 1px), #10182833 10%); }
  .light-icon { position: absolute; inset: auto 0 16px; display: flex; justify-content: center; }
  .light-icon :global(svg) { width: 38px; height: 38px; padding: 6px; border-radius: 50%; background: var(--surface); }
  .vertical-input { position: absolute; inset: 0; width: 100%; height: 100%; margin: 0; opacity: 0; writing-mode: vertical-lr; direction: rtl; cursor: ns-resize; touch-action: none; }
  .light-meter:has(input:focus-visible) { outline: 3px solid var(--primary); outline-offset: 3px; }
  .light-meter.unreported { border-style: dashed; }
  .meter-caption { grid-column: 1 / -1; }
  .fan-dial { display: grid; place-items: center; width: min(100%, 180px); aspect-ratio: 1; padding: 10px; border-radius: 50%; background: conic-gradient(from 220deg, var(--primary) 0 var(--sweep), var(--line) var(--sweep) 360deg); }
  .fan-disc { display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 7px; width: 100%; height: 100%; border-radius: 50%; background: var(--surface); }
  .fan-icon { color: var(--muted); }
  .fan-icon :global(svg) { width: 38px; height: 38px; }
  .fan-disc strong { font-size: 28px; font-weight: 500; }
  .fan-disc > span:last-child { color: var(--muted); font-size: 14px; }
  .fan-adjust { display: flex; flex-direction: column; width: 100%; font-size: 15px; }
  .fan-adjust > span:first-child { display: none; }
  .fan-adjust input { min-height: 64px; width: 100%; margin: 0; accent-color: var(--primary); touch-action: none; }
  .range-ends { display: flex; justify-content: space-between; color: var(--muted); font-size: 13px; }
  .shade-window { position: relative; width: min(100%, 190px); height: 180px; overflow: hidden; border: 8px solid var(--line); border-radius: 6px; background: var(--surface); }
  .window-cross { position: absolute; inset: 0; background: linear-gradient(to right, transparent 48%, var(--line) 48% 52%, transparent 52%); }
  .shade-fabric { position: absolute; inset: 0 0 auto; min-height: 4px; border-bottom: 4px solid var(--primary); background: repeating-linear-gradient(to bottom, var(--high) 0 15px, var(--line) 15px 17px); }
  .garage .window-cross { display: none; }
  .garage .shade-fabric { background: repeating-linear-gradient(to bottom, var(--high) 0 35px, var(--line) 35px 39px); }
  .shade-window.unknown { border-style: dashed; background: var(--high); }
  .shade-window.unknown .window-cross, .shade-window.unknown .shade-fabric { display: none; }
  .shade-unknown { position: absolute; inset: 0; display: grid; place-items: center; font-size: 60px; color: var(--muted); }
  .thermostat { display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 10px; width: min(100%, 205px); aspect-ratio: 1; padding: 16px; border: 2px solid var(--line); border-radius: 50%; background: var(--surface); text-align: center; }
  .thermostat > strong { font-size: 52px; line-height: 1.1; font-weight: 500; }
  .thermostat > strong.missing { font-size: 24px; }
  .climate-activity { font-size: 16px; color: var(--muted); }
  .target-card { display: flex; flex-direction: column; gap: 6px; padding: 14px; border-radius: var(--card); background: var(--canvas); }
  .target-card > strong { font-size: 28px; font-weight: 500; }
  .target-note { color: var(--muted); font-size: 15px; }
  .state-emblem { display: grid; place-items: center; width: min(100%, 160px); aspect-ratio: 1; border: 2px solid var(--line); border-radius: 50%; background: var(--surface); color: var(--muted); }
  .state-emblem.active { background: var(--selected); color: var(--on-selected); border-color: var(--primary); }
  .state-emblem :global(svg) { width: 46%; height: 46%; }
  .power-control, .level-steps button { min-height: 52px; min-width: 48px; border: 1px solid var(--line); border-radius: var(--control); background: var(--high); color: var(--ink); font-size: 19px; touch-action: pan-y; }
  .power-control { min-height: 64px; display: flex; align-items: center; gap: 12px; width: 100%; padding: 10px 16px; text-align: left; }
  .power-control.on { background: var(--selected); color: var(--on-selected); border-color: var(--primary); }
  .power-control svg { width: 26px; height: 26px; }
  .level-steps { display: flex; gap: 12px; }
  .level-steps button { flex: 1; display: grid; place-items: center; padding: 10px; }
  button:focus-visible, .fan-adjust input:focus-visible { outline: 3px solid var(--primary); outline-offset: 3px; }
  button:disabled { opacity: .6; cursor: default; }
  .reading-note, .control-feedback, .control-note { margin: 0; color: var(--muted); font-size: 15px; line-height: 1.35; }
  .control-note { color: var(--on-error); background: var(--error); border-radius: var(--control); padding: 10px; }
  [data-available='false'] .instrument { color: var(--muted); }
  @media (max-height: 780px) {
    .device-focus { padding: 10px; gap: 18px; }
    .instrument { padding: 10px; gap: 8px; }
    .light-meter { height: 148px; }
    .device-information { gap: 8px; }
    .device-heading h2 { margin: 2px 0 6px; font-size: 24px; }
    .device-heading { display: grid; grid-template-columns: 1fr auto; align-items: center; column-gap: 12px; }
    .state-tag { grid-area: 1 / 2 / 3; }
    .power-control { padding: 6px 12px; }
    .level-steps button { min-height: 48px; padding: 6px; }
    .thermostat { width: min(100%, 182px); }
  }
  @media (max-width: 540px) { .device-focus { grid-template-columns: minmax(0, 1fr); gap: 16px; } .instrument { padding: 12px; } .light-meter { height: 160px; } }
</style>
