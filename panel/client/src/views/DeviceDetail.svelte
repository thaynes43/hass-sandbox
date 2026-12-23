<script lang="ts">
  import type { Snippet } from 'svelte'
  import { brightnessPercent, describe, type Entry } from '../core/view-model.ts'
  import type { DeviceControls } from '../core/device-controls.ts'
  import { deviceDetails, deviceReadings, FAVORITES, kelvin } from '../core/device-details.ts'
  import { now } from '../shell/runtime.ts'
  import { devicePress } from './device-press.ts'
  import EntryControls from './EntryControls.svelte'
  import { notSent, type Lost } from './room-gestures.ts'
  import Slider from './Slider.svelte'

  // The viewer build has no controls: it keeps the readings and leaves the rest out.
  let { entry, controls, adjustments }: { entry: Entry; controls?: DeviceControls; adjustments?: Snippet } = $props()

  const glyphs = {
    power: 'M12 3v9M7 6a8 8 0 1 0 10 0', minus: 'M5 12h14', plus: 'M5 12h14M12 5v14',
    slats: 'M4 4h16M4 9h16M4 14h16M4 19h16', shut: 'M4 4h16v16H4ZM4 9h16M4 14h16',
    up: 'M12 20V4m-7 7 7-7 7 7', stop: 'M6 6h12v12H6Z', down: 'M12 4v16m-7-7 7 7 7-7',
    play: 'M7 4l13 8-13 8Z', pause: 'M8 5v14M16 5v14', toggle: 'M3 5l9 7-9 7ZM16 6v12M20.5 6v12', previous: 'M19 5 9 12l10 7ZM5 5v14', next: 'M5 5l10 7-10 7ZM19 5v14',
    sound: 'M4 9h4l5-4v14l-5-4H4ZM16.5 9a4.5 4.5 0 0 1 0 6M19 6.5a8 8 0 0 1 0 11', silent: 'M4 9h4l5-4v14l-5-4H4ZM16.5 9.5l5 5m0-5-5 5',
  } as const
  const SHADE: Record<string, keyof typeof glyphs> = { Open: 'up', Stop: 'stop', Close: 'down', 'Tilt Open': 'slats', 'Tilt Close': 'shut' }
  type Act = { enabled: boolean; pending: boolean; invoke(): void }

  const { kind, label } = $derived(entry)
  const reading = $derived(describe(entry, $now))
  const available = $derived(reading.tone !== 'na')
  const isOn = $derived(available && entry.state === 'on')
  const entrance = $derived(['garage', 'gate', 'door'].includes(String(entry.attributes.device_class)))
  const stateLabel = $derived(kind !== 'scene' || (!available && entry.state !== 'unknown') ? kind === 'climate' && available ? words(entry.state) : reading.value
    : available ? 'Available' : 'Last activation unknown')
  const power = $derived(controls?.power(entry))
  const level = $derived(controls?.level(entry))
  const volume = $derived(controls?.volume(entry))
  const player = $derived(controls?.playback(entry))
  // Its row stays when a player has nothing to play or pause for a moment, as a TV between two apps.
  const transport = $derived.by(() => {
    if (import.meta.env.VITE_PANEL_CONTROLS !== '1') return
    if (player) return { ...player, name: player.operation === 'play' ? 'Play' : 'Pause', icon: player.operation }
    if (more.toggle) return { ...more.toggle, name: 'Play or pause', icon: 'toggle' as const }
    const rest = controls?.action(entry, 'play') ?? controls?.action(entry, 'pause')
    return rest && { ...rest, name: entry.state === 'buffering' ? 'Pause' : 'Play', icon: entry.state === 'buffering' ? 'pause' as const : 'play' as const }
  })
  const more: Partial<ReturnType<typeof deviceDetails>> = $derived(import.meta.env.VITE_PANEL_CONTROLS === '1' ? deviceDetails(controls, entry) : deviceReadings(entry))
  const buttons = $derived(import.meta.env.VITE_PANEL_CONTROLS === '1' && !adjustments ? controls?.adjustments(entry) ?? [] : [])
  const of = $derived(entry.key)

  function words(value: unknown): string {
    const text = typeof value === 'string' ? value.replaceAll('_', ' ') : ''
    return text && text[0].toUpperCase() + text.slice(1)
  }
  function number(name: string, min = -76, max = 212): number | null {
    const raw = available ? entry.attributes[name] : null
    const value = typeof raw === 'string' && /^-?\d+(\.\d+)?$/.test(raw.trim()) ? Number(raw) : raw
    return typeof value === 'number' && value >= min && value <= max ? value : null
  }
  const percent = (value: number | null) => value === null ? 'Not reported' : `${Math.round(value)}%`
  const degrees = (value: number | null) => value === null ? 'Not reported' : `${Number(value.toFixed(1))}°`

  // The large reading: a light's brightness, a fan's speed, how far a shade is open.
  const amount = $derived.by(() => {
    if (kind === 'cover') return number('current_position', 0, 100)
    if (kind === 'light') {
      const value = number('brightness', 0, 255)
      return value === null ? null : brightnessPercent(value)
    }
    return kind === 'fan' ? number('percentage', 0, 100) : null
  })
  // Every slide passes its value through here. One that sent nothing says why, as long as a
  // refused command does, and the next slide clears it.
  const RAISED = 'Close the shade to tilt'
  let lost = $state.raw('')
  function held(value: number | null, why?: Lost, tilt?: boolean) {
    if (import.meta.env.VITE_PANEL_CONTROLS === '1') lost = why && entry ? tilt && !more.tilts ? 'Not sent · ' + RAISED : notSent(why, entry, controls) : ''
    return value
  }
  if (import.meta.env.VITE_PANEL_CONTROLS === '1') {
    $effect(() => {
      if (!lost) return
      if (pending) return void (lost = '') // a newer command was sent
      const timer = setTimeout(() => lost = '', 5000)
      return () => clearTimeout(timer)
    })
  }
  let draft = $state.raw<number | null>(null)
  const shown = $derived(isOn ? amount : available && entry.state === 'off' ? 0 : null)
  const levelText = $derived(draft !== null ? percent(draft) : isOn && amount !== null ? percent(amount) : stateLabel)
  let place = $state.raw<number | null>(null)
  let loud = $state.raw<number | null>(null)
  const sounding = $derived(loud ?? volume?.value ?? (number('volume_level', 0, 1) === null ? null : Math.round(Number(number('volume_level', 0, 1)) * 100)))
  let tilted = $state.raw<number | null>(null)
  let warm = $state.raw<number | null>(null)

  const target = $derived(number('temperature'))
  const low = $derived(number('target_temp_low'))
  const high = $derived(number('target_temp_high'))
  const range = $derived(target === null && low !== null && high !== null && low <= high && /^(auto|heat_cool)$/.test(entry.state ?? ''))

  const actions = $derived([power, level, volume, player, more.warmth, more.hue, more.position, more.tilt, more.next, more.previous, more.mute, more.off, more.toggle, ...buttons])
  const note = $derived(lost || actions.find(action => action?.note)?.note)
  const pending = $derived(actions.some(action => action?.pending))

  const { press, move, cancel, keyPress, invoke } = devicePress()
  function step(delta: number): Act | undefined {
    if (!level) return
    const { value, steps, enabled } = level
    const next = steps ? steps[steps.indexOf(value) + Math.sign(delta)] : Math.max(1, Math.min(100, value + delta))
    return { ...level, enabled: enabled && !!next && next !== value && (delta > 0 || value > 1), invoke: () => { if (next) level.invoke(next) } }
  }
  const go = (percent: number): Act | undefined => more.position &&
    { ...more.position, enabled: more.position.enabled && (more.position.passing || percent !== more.position.value), invoke: () => more.position?.invoke(percent) }
</script>

{#snippet key(action: Act | undefined, name: string, text = '', icon?: keyof typeof glyphs, testid?: string, look = '', tint?: string)}
  {@const act = action?.enabled && !action.pending ? action.invoke : undefined}
  {#if import.meta.env.VITE_PANEL_CONTROLS === '1'}
  <button type="button" class="key {look}" data-testid={testid} disabled={!act} aria-label={name} aria-busy={!!action?.pending} style:--tint={tint}
    onpointerdown={event => press(event, act)} onpointermove={move} onpointercancel={cancel} onblur={cancel}
    onkeydown={event => keyPress(event, act)} onclick={event => invoke(event, act)}>
    {#if icon}<svg viewBox="0 0 24 24" aria-hidden="true"><path d={glyphs[icon]} /></svg>{/if}{text}
  </button>
  {/if}
{/snippet}

<article class="device-focus" data-testid="device-detail" data-kind={kind} data-available={available}>
  {#if kind === 'light' || kind === 'fan'}
    <div class="meter" style:--fill={kind === 'light' ? more.tint ?? 'light-dark(#f0a63a, #e9b25c)' : null}>
      <Slider {level} {of} {shown} ondraft={(value, why) => draft = held(value, why)} upright testid="device-level" text={levelText} name={`${label} ${kind === 'light' ? 'brightness' : 'fan speed'}`} />
    </div>
  {:else if kind === 'cover'}
    <div class="meter window" class:entrance>
      <Slider level={more.position} {of} shown={amount} ondraft={(value, why) => place = held(value, why)} upright look="shade" min={0} testid="device-position" text={percent(place ?? amount)} name={`${label} position`} />
    </div>
  {:else if kind === 'climate'}
    <div class="thermostat"><span>Now</span><strong class:missing={number('current_temperature') === null}>{degrees(number('current_temperature'))}</strong>
      <span>{words(entry.attributes.hvac_action) || stateLabel}</span></div>
  {/if}

  <section aria-label="{label} controls">
    <div class="reading">
      <p>
        {#if kind === 'light' || kind === 'fan'}
          <strong>{levelText}</strong>
          <span>{draft !== null ? 'Release to set' : isOn ? kind === 'light' ? 'Brightness' : 'Fan speed' : available && amount ? `Last at ${percent(amount)}` : ''}</span>
        {:else if kind === 'cover'}
          <strong>{place !== null ? `${place}%` : stateLabel}</strong>
          <span>{place !== null ? 'Release to move' : amount === null ? 'Position not reported' : `${percent(amount)} open`}</span>
        {:else if kind === 'climate'}
          <strong>{range ? `${degrees(low)} – ${degrees(high)}` : degrees(target)}</strong><span>{range ? 'Target range' : 'Target temperature'} · {stateLabel}</span>
        {:else if kind === 'media_player'}
          <strong class="track clamp2">{reading.title === label ? stateLabel : reading.title}</strong>
          <span>{reading.title === label ? '' : [entry.attributes.media_artist, stateLabel].filter(Boolean).join(' · ')}</span>
        {:else}
          <strong class:track={kind === 'scene'}>{stateLabel}</strong><span>{available ? reading.detail : ''}</span>
        {/if}
      </p>
      {#if import.meta.env.VITE_PANEL_CONTROLS === '1' && level}
        {@const what = kind === 'light' ? 'brightness' : 'fan speed'}
        {@render key(step(-5), `Decrease ${label} ${what} by ${level.steps ? 'one step' : '5 percent'}`, '', 'minus')}
        {@render key(step(5), `Increase ${label} ${what} by ${level.steps ? 'one step' : '5 percent'}`, '', 'plus')}
      {:else if import.meta.env.VITE_PANEL_CONTROLS === '1' && kind === 'climate'}
        {#each buttons as button (button.id)}
          {@render key(button, `Target ${button.label} ${label}`, '', button.id.endsWith('up') ? 'plus' : 'minus', button.id)}
        {/each}
      {:else if import.meta.env.VITE_PANEL_CONTROLS === '1' && more.off}
        {@render key(more.off, `Turn off ${label}`, 'Off', 'power', 'media-off', 'off')}
      {/if}
    </div>

    {@render adjustments?.()}

    {#if import.meta.env.VITE_PANEL_CONTROLS === '1' && power}
      <!-- One side is where the device is now. Only the other can be pressed. A state that is
           neither on nor off marks no side. -->
      <div class="pair" class:warm={kind === 'light'}>
        {#each [false, true] as on (on)}
          {@const here = entry.state === (on ? 'on' : 'off')}
          {@render key(here ? undefined : power, `Turn ${on ? 'on' : 'off'} ${label}`, on ? 'On' : 'Off', undefined, here || (!isOn && !on) ? undefined : 'device-power', here ? 'here' : '')}
        {/each}
      </div>
    {/if}

    {#if import.meta.env.VITE_PANEL_CONTROLS === '1' && !adjustments && (kind === 'lock' || (kind === 'cover' && entrance))}
      <EntryControls {entry} />
    {:else if import.meta.env.VITE_PANEL_CONTROLS === '1' && kind === 'cover' && buttons.length}
      {#each [/^device-(?!tilt)/, /-tilt/] as row (row)}
        {@const keys = buttons.filter(button => row.test(button.id))}
        {#if keys.length}
          <div class="row">
            {#each keys as button (button.id)}{@render key(button, `${button.label} ${label}`, button.label, SHADE[button.label], button.id)}{/each}
          </div>
        {/if}
      {/each}
    {:else if import.meta.env.VITE_PANEL_CONTROLS === '1' && kind === 'scene'}
      {#each buttons as button (button.id)}{@render key(button, `${button.label} ${label}`, button.label, 'play', button.id, 'main')}{/each}
    {/if}

    {#if import.meta.env.VITE_PANEL_CONTROLS === '1' && more.position}
      <div class="row" role="group" aria-label="Positions">
        {#each [25, 50, 75] as percent (percent)}{@render key(go(percent), `Set ${label} to ${percent} percent open`, `${percent}%`)}{/each}
      </div>
    {/if}
    {#if import.meta.env.VITE_PANEL_CONTROLS === '1' && more.tilt}
      <div class="tune"><p>Tilt <span>{more.tilts ? `${tilted ?? more.tilt.value}%` : RAISED}</span></p>
        <Slider level={more.tilt} {of} shown={more.tilt.value} ondraft={(value, why) => tilted = held(value, why, true)} min={0} testid="device-tilt" text={more.tilts ? percent(tilted ?? more.tilt.value) : RAISED} name={`${label} tilt`} /></div>
    {/if}

    {#if import.meta.env.VITE_PANEL_CONTROLS === '1' && more.warmth}
      {@const value = warm ?? more.warmth.value}
      <div class="tune warmth"><p>Color temperature <span>{value < 0 ? '' : `${kelvin(value)} K`}</span></p>
        <Slider level={more.warmth} {of} shown={more.warmth.value < 0 ? null : more.warmth.value} ondraft={(value, why) => warm = held(value, why)} look="mark" min={more.warmth.min} max={more.warmth.max}
          testid="device-warmth" text={value < 0 ? 'Not reported' : `${kelvin(value)} K`} name={`${label} color temperature`} /></div>
    {/if}
    {#if import.meta.env.VITE_PANEL_CONTROLS === '1' && more.hue}
      <div class="tune hue"><p>Color</p>
        <Slider level={more.hue} {of} shown={more.hue.value < 0 ? null : more.hue.value} ondraft={held} look="mark" min={0} max={71} testid="device-hue"
          text={more.hue.value < 0 ? 'White' : `Hue ${more.hue.value * 5} degrees`} name={`${label} color`} /></div>
      <div class="row swatches" role="group" aria-label="Favorite colors" style:--tint={`hsl(${more.hue.value * 5} 100% 60%)`}>
        {#each FAVORITES as shade (shade.name)}{@render key(more.favorite?.(shade), `${shade.name} for ${label}`, '', undefined, undefined, 'swatch', `hsl(${shade.hue * 5} 100% ${100 - shade.saturation / 2}%)`)}{/each}
        {#if more.vivid}
          <Slider level={more.vivid} {of} shown={more.vivid.value} ondraft={held} look="mark" min={1} max={5} text={`${more.vivid.value * 20}%`} name={`${label} color strength`} />
        {/if}
      </div>
    {/if}

    {#if kind === 'media_player'}
      {#if import.meta.env.VITE_PANEL_CONTROLS === '1' && transport}
        <div class="transport">
          {#if more.previous}{@render key(more.previous, `Previous track ${label}`, '', 'previous', 'media-previous')}{/if}
          {@render key(transport, `${transport.name} ${label}`, '', transport.icon, `media-${transport.icon}`, 'main')}
          {#if more.next}{@render key(more.next, `Next track ${label}`, '', 'next', 'media-next')}{/if}
        </div>
      {/if}
      {#if sounding !== null || buttons.some(button => button.id === 'volume-up')}
        <div class="tune"><p class="volume">Volume <span>{more.muted ? 'Muted' : sounding === null ? '' : `${sounding}%`}</span></p>
          <div class="row">
            {#if import.meta.env.VITE_PANEL_CONTROLS === '1' && more.mute}{@render key(more.mute, `${more.muted ? 'Unmute' : 'Mute'} ${label}`, '', more.muted ? 'silent' : 'sound', 'media-mute', more.muted ? 'here' : '')}{/if}
            {#each buttons.filter(button => button.id === 'volume-down') as button (button.id)}{@render key(button, `Volume ${button.label} ${label}`, '', 'minus', button.id)}{/each}
            <Slider level={volume} {of} shown={volume?.value ?? sounding} ondraft={(value, why) => loud = held(value, why)} min={0} testid="device-volume" text={`${sounding}%`} name={`${label} volume`} />
            {#each buttons.filter(button => button.id === 'volume-up') as button (button.id)}{@render key(button, `Volume ${button.label} ${label}`, '', 'plus', button.id)}{/each}
          </div></div>
      {/if}
    {:else if kind === 'climate' && number('current_humidity', 0, 100) !== null}
      <p class="told">Humidity {percent(number('current_humidity', 0, 100))}</p>
    {/if}

    {#if import.meta.env.VITE_PANEL_CONTROLS === '1' && kind !== 'lock' && !entrance && (note || actions.some(Boolean))}
      <!-- Its line is always there, so nothing above it moves with a press. -->
      <p class="told" class:fault={!pending && note && note !== 'Scene activated'} role="status">{pending ? 'Updating…' : note}</p>
    {/if}
  </section>
</article>

<style>
  .device-focus { display: flex; gap: 36px; padding: 4px 12px 12px; color: var(--ink); }
  .meter { display: flex; }
  section { display: flex; flex: 1; flex-direction: column; justify-content: center; gap: 16px; min-width: 0; }
  .reading, .row, .transport { display: flex; align-items: center; gap: 10px; }
  .reading > p { flex: 1; min-width: 0; }
  .reading strong { display: block; font: 500 clamp(36px, 3vw, 52px)/1.1 var(--font); letter-spacing: -.02em; overflow-wrap: anywhere; }
  .reading .track { font-size: clamp(26px, 2vw, 34px); line-height: 1.2; }
  .reading span, .thermostat > span { display: block; min-height: 24px; color: var(--muted); font: 400 18px/24px var(--font); }
  .key { flex: 1; display: flex; align-items: center; justify-content: center; gap: 10px; min-width: 64px; min-height: 64px; padding: 0 12px; border-radius: 18px; background: var(--high); color: var(--ink); font: 500 19px/1.2 var(--font); touch-action: pan-y; }
  .reading .key, .tune .key { flex: none; width: 64px; padding: 0; }
  .reading .off { width: auto; padding: 0 22px; }
  .key svg { width: 24px; height: 24px; }
  .key:disabled { opacity: .55; }
  .key:focus-visible { outline: 3px solid var(--primary); outline-offset: 2px; }
  .key.here, .key.main { background: var(--selected); color: var(--on-selected); }
  .key.here:disabled { opacity: 1; }
  .pair { display: flex; gap: 4px; padding: 4px; border-radius: 22px; background: var(--high); }
  .pair .key { min-height: 64px; background: none; }
  .pair .key.here { background: var(--selected); }
  .pair.warm .key.here:last-child { background: var(--attention); color: var(--ink); }
  .pair .key[aria-busy='true'] { opacity: 1; background: color-mix(in srgb, var(--selected) 50%, transparent); }
  .transport { justify-content: center; gap: 20px; }
  .transport .key { flex: none; width: 72px; height: 72px; padding: 0; border-radius: 50%; }
  .transport .main { width: 88px; height: 88px; }
  .key.swatch { flex: none; width: 56px; min-width: 56px; min-height: 56px; padding: 0; border-radius: 50%; background: var(--tint); }
  .tune { display: flex; flex-direction: column; gap: 6px; }
  .tune > p { display: flex; justify-content: space-between; font: 500 17px/22px var(--font); }
  .tune > p > span { color: var(--muted); }
  .warmth { --track: linear-gradient(to right, #ff9a3d, #ffd9a8 35%, #fff6ea 62%, #cfe0ff); }
  .hue { --track: linear-gradient(to right, red, #ff0 17%, lime 33%, cyan 50%, blue 67%, #f0f 83%, red); }
  .swatches { --track: linear-gradient(to right, #fff, var(--tint)); }
  .window { --slat: 20px; --track: linear-gradient(light-dark(#b9dcf7, #41678a), light-dark(#e6f3fb, #6f94ad)); --fill: repeating-linear-gradient(light-dark(#f4f1ea, #56627a) 0 calc(var(--slat) - 3px), light-dark(#d8d3c7, #465169) 0 var(--slat)); }
  .window.entrance { --slat: 40px; }
  .thermostat { display: grid; flex: none; align-self: center; place-content: center; justify-items: center; gap: 4px; width: 210px; height: 210px; border: 3px solid var(--line); border-radius: 50%; }
  .thermostat strong { font: 500 54px/1.1 var(--font); }
  .thermostat strong.missing { font-size: 22px; }
  .told { min-height: 22px; color: var(--muted); font: 400 17px/22px var(--font); }
  .told.fault { margin-block: -10px; padding: 10px 14px; border-radius: 14px; background: var(--error); color: var(--on-error); }
  @media (max-height: 780px) {
    .device-focus { gap: 28px; padding: 0 6px 6px; }
    section { gap: 11px; }
    .key { min-height: 56px; }
    .thermostat { width: 180px; height: 180px; }
    .transport .key { width: 64px; height: 64px; }
    .transport .main { width: 76px; height: 76px; }
  }
  @media (max-width: 540px) { .device-focus { flex-direction: column; align-items: stretch; } .meter, .thermostat { align-self: center; } }
</style>
