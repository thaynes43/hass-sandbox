<script lang="ts">
  import type { Snippet } from 'svelte'
  import { brightnessPercent, describe, type Entry } from '../core/view-model.ts'
  import type { DeviceControls } from '../core/device-controls.ts'
  import { deviceDetails, deviceReadings, FAVORITES, kelvin } from '../core/device-details.ts'
  import { deviceKeys, type KeyRow } from '../core/device-keys.ts'
  import { lapsed, now } from '../shell/runtime.ts'
  import { devicePress } from './device-press.ts'
  import Icon from '../shell/Icon.svelte'
  import ColorWheel from './ColorWheel.svelte'
  import EntryControls from './EntryControls.svelte'
  import KeyRows from './KeyRows.svelte'
  import MusicTrack from './MusicTrack.svelte'
  import Photo from './Photo.svelte'
  import { notSent, type Lost } from './room-gestures.ts'
  import Slider from './Slider.svelte'
  import SpeakerRows from './SpeakerRows.svelte'
  import ThermostatKeys from './ThermostatKeys.svelte'

  // The viewer build has no controls: it keeps the readings and leaves the rest out.
  let { entry, controls, adjustments }: { entry: Entry; controls?: DeviceControls; adjustments?: Snippet } = $props()

  const glyphs = {
    minus: 'M5 12h14', plus: 'M5 12h14M12 5v14', up: 'M12 20V4m-7 7 7-7 7 7', stop: 'M6 6h12v12H6Z', down: 'M12 4v16m-7-7 7 7 7-7',
    play: 'M7 4l13 8-13 8Z',
  } as const
  const SHADE: Record<string, keyof typeof glyphs> = { Open: 'up', Stop: 'stop', Close: 'down' }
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
  const more: Partial<ReturnType<typeof deviceDetails>> = $derived(import.meta.env.VITE_PANEL_CONTROLS === '1' ? deviceDetails(controls, entry) : deviceReadings(entry))
  const buttons = $derived(import.meta.env.VITE_PANEL_CONTROLS === '1' && !adjustments ? controls?.adjustments(entry) ?? [] : [])
  const of = $derived(entry.key)
  // The rows of keys that the gateway describes. Without its list a player still has Play or Pause.
  let picked: Record<string, string> = $state.raw({})
  const described = $derived(import.meta.env.VITE_PANEL_CONTROLS === '1' && !adjustments ? deviceKeys(controls, entry, picked) : undefined)
  const rows: KeyRow[] = $derived(described?.rows.length || !player ? described?.rows ?? [] :
    [{ all: [[player.operation, words(player.operation), { off: !player.enabled }]] }])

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
  // A garage door's keys carry this line above them. A display without keys has it under the state.
  const doorKeys = $derived(import.meta.env.VITE_PANEL_CONTROLS === '1' && !adjustments && kind === 'cover' && entrance)
  const opening = $derived(amount === null ? 'Position not reported' : `${percent(amount)} open`)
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

  const actions = $derived([power, level, volume, player, more.warmth, more.color, more.position, more.tilt, ...buttons])
  // What the rows say that only the speaker's own sheet has.
  let told = $state.raw({ note: '', waits: false })
  const note = $derived(lost || described?.note || told.note || actions.find(action => action?.note)?.note)
  const pending = $derived(told.waits || !!Object.keys(described?.asked ?? {}).length || actions.some(action => action?.pending))

  const { press, move, cancel, keyPress, invoke } = devicePress()
  function step(delta: number): Act | undefined {
    if (!level) return
    const { value, steps, enabled } = level
    const next = steps ? steps[steps.indexOf(value) + Math.sign(delta)] : Math.max(1, Math.min(100, value + delta))
    return { ...level, enabled: enabled && !!next && next !== value && (delta > 0 || value > 1), invoke: () => { if (next) level.invoke(next) } }
  }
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

<article class="device-focus" class:gone={entry.gone} data-testid="device-detail" data-kind={kind} data-available={available}>
  {#if more.plain}
    <!-- Its keys are all there is. -->
  {:else if kind === 'light' || kind === 'fan'}
    <div class="meter" class:lamp={kind === 'light'} style:--fill={kind === 'light' && !$lapsed ? more.tint ?? 'var(--glow)' : null}>
      <Slider {level} {of} {shown} ondraft={(value, why) => draft = held(value, why)} upright testid="device-level" text={levelText} name={`${label} ${kind === 'light' ? 'brightness' : 'fan speed'}`} />
    </div>
  {:else if kind === 'cover'}
    <div class="meter window" class:entrance>
      <Slider level={more.position} {of} shown={amount} ondraft={(value, why) => place = held(value, why)} upright look="shade" min={0} testid="device-position" text={percent(place ?? amount)} name={`${label} position`} />
    </div>
  {:else if kind === 'climate'}
    <div class="thermostat"><span>Now</span><strong class:missing={number('current_temperature') === null}>{degrees(number('current_temperature'))}</strong>
      <span>{words(entry.attributes.hvac_action) || stateLabel}</span></div>
  {:else if entry.art || rows.some(row => row.tile)}
    <!-- A speaker keeps the place while nothing plays, so that no key moves when a cover comes or goes. -->
    <div class="sleeve"><Icon name="speaker" />{#if entry.art}<Photo keep {of} revision={entry.art} />{/if}</div>
  {/if}

  {#snippet summary()}
    <div class="reading">
      <p>
        {#if kind === 'light' || kind === 'fan'}
          <strong>{levelText}</strong>
          <span>{draft !== null ? 'Release to set' : more.plain ? '' : isOn ? kind === 'light' ? 'Brightness' : 'Fan speed' : available && amount ? `Last at ${percent(amount)}` : ''}</span>
        {:else if kind === 'cover'}
          <strong>{place !== null ? `${place}%` : stateLabel}</strong>
          {#if !doorKeys}<span>{place !== null ? 'Release to move' : opening}</span>{/if}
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
      {/if}
    </div>
  {/snippet}
  <section aria-label="{label} controls">
    {#if import.meta.env.VITE_PANEL_CONTROLS === '1' && kind === 'climate' && !adjustments}
      <ThermostatKeys {entry}>{@render summary()}</ThermostatKeys>
    {:else}
      {@render summary()}
    {/if}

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

    {#if import.meta.env.VITE_PANEL_CONTROLS === '1' && !adjustments && (kind === 'lock' || doorKeys)}
      <EntryControls {entry} about={opening} />
    {:else if import.meta.env.VITE_PANEL_CONTROLS === '1' && kind === 'cover' && buttons.length}
      <div class="row">
        {#each buttons as button (button.id)}{@render key(button, `${button.label} ${label}`, button.label, SHADE[button.label], button.id)}{/each}
      </div>
    {:else if import.meta.env.VITE_PANEL_CONTROLS === '1' && kind === 'scene'}
      {#each buttons as button (button.id)}{@render key(button, `${button.label} ${label}`, button.label, 'play', button.id, 'main')}{/each}
    {/if}

    {#snippet keyRows()}
      {#if import.meta.env.VITE_PANEL_CONTROLS === '1' && described}
        <KeyRows {rows} of={label} asked={described.asked}
          press={(row, value, more) => { if (row.op) picked = { ...picked, [row.op]: value }; described.press(row, value, more) }} />
      {/if}
    {/snippet}
    {#if import.meta.env.VITE_PANEL_CONTROLS !== '1' || adjustments || kind !== 'media_player'}
      <MusicTrack {entry} />
      {@render keyRows()}
    {:else}
      <SpeakerRows {entry} tell={(note, waits) => told = { note, waits }}>{@render keyRows()}</SpeakerRows>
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

    {#if kind === 'media_player'}
      {#if sounding !== null && (volume || !rows.some(row => row.name))}
        <div class="tune"><p class="volume">Volume <span>{more.muted ? 'Muted' : `${sounding}%`}</span></p>
          <div class="row">
            {#each buttons.filter(button => button.id === 'volume-down') as button (button.id)}{@render key(button, `Volume ${button.label} ${label}`, '', 'minus', button.id)}{/each}
            <Slider level={volume} {of} shown={volume?.value ?? sounding} ondraft={(value, why) => loud = held(value, why)} min={0} testid="device-volume" text={`${sounding}%`} name={`${label} volume`} />
            {#each buttons.filter(button => button.id === 'volume-up') as button (button.id)}{@render key(button, `Volume ${button.label} ${label}`, '', 'plus', button.id)}{/each}
          </div></div>
      {/if}
    {:else if kind === 'climate' && number('current_humidity', 0, 100) !== null}
      <p class="told">Humidity {percent(number('current_humidity', 0, 100))}</p>
    {/if}

    {#if import.meta.env.VITE_PANEL_CONTROLS === '1' && kind !== 'lock' && !entrance && (note || rows.length || told.note || actions.some(Boolean))}
      <!-- Its line is always there, so nothing above it moves with a press. -->
      <p class="told" class:fault={!pending && note && note !== 'Scene activated'} role="status">{pending ? 'Updating…' : note}</p>
    {/if}
  </section>
  {#if import.meta.env.VITE_PANEL_CONTROLS === '1' && more.color}
    <div class="colors">
      <ColorWheel level={more.color} {of} ondraft={held} name={`${label} color`} />
      <div class="row swatches" role="group" aria-label="Favorite colors">
        {#each FAVORITES as shade (shade.name)}{@render key(more.favorite?.(shade), `${shade.name} for ${label}`, '', undefined, undefined, 'swatch', `hsl(${shade.hue * 5} 100% ${100 - shade.saturation / 2}%)`)}{/each}
      </div>
    </div>
  {/if}
</article>

<style>
  .device-focus { display: flex; gap: 36px; padding: 4px 12px 12px; color: var(--ink); }
  /* An opened list makes the sheet longer. What stands beside the keys stays as it is, and in view. */
  .meter { display: flex; max-height: 480px; }
  .meter, .colors { position: sticky; top: 0; }
  section { display: flex; flex: 1; flex-direction: column; justify-content: center; gap: 16px; min-width: 0; }
  .reading, .row { display: flex; align-items: center; gap: 10px; }
  .reading > p { flex: 1; min-width: 0; }
  .reading strong { display: block; font: 500 clamp(36px, 3vw, 52px)/1.1 var(--font); letter-spacing: -.02em; overflow-wrap: anywhere; }
  .reading .track { font-size: clamp(26px, 2vw, 34px); line-height: 1.2; }
  .reading span, .thermostat > span { display: block; min-height: 24px; color: var(--muted); font: 400 18px/24px var(--font); }
  .key { flex: 1; display: flex; align-items: center; justify-content: center; gap: 10px; min-width: 64px; min-height: 64px; padding: 0 12px; border-radius: 18px; background: var(--high); color: var(--ink); font: 500 19px/1.2 var(--font); touch-action: pan-y; }
  .reading .key, .tune .key { flex: none; width: 64px; padding: 0; }
  svg { flex: none; width: 24px; height: 24px; }
  .key:disabled { opacity: .55; }
  .key:focus-visible { outline: 3px solid var(--primary); outline-offset: 2px; }
  .key.here, .key.main { background: var(--selected); color: var(--on-selected); }
  .key.here:disabled { opacity: 1; }
  .pair { display: flex; gap: 4px; padding: 4px; border-radius: 22px; background: var(--high); }
  .pair .key { min-height: 64px; background: none; }
  /* The side where the device is now is ringed as well as tinted: the tint alone is within 1.35:1 of the track. */
  .pair .key.here { background: var(--selected); box-shadow: inset 0 0 0 2px var(--primary); }
  .pair.warm .key.here:last-child { background: var(--attention); color: var(--ink); }
  .pair .key[aria-busy='true'] { opacity: 1; background: color-mix(in srgb, var(--selected) 50%, transparent); }
  .key.swatch { flex: none; width: 56px; min-width: 56px; min-height: 56px; padding: 0; border: 1px solid var(--line); border-radius: 50%; background: var(--tint); }
  .tune { display: flex; flex-direction: column; gap: 6px; }
  .tune > p { display: flex; justify-content: space-between; font: 500 17px/22px var(--font); }
  .tune > p > span { color: var(--muted); }
  .warmth { --track: linear-gradient(to right, #ff9a3d, #ffd9a8 35%, #fff6ea 62%, #cfe0ff); }
  .colors { display: grid; flex: none; align-self: flex-start; gap: 16px; width: clamp(254px, 25vw, 320px); }
  .swatches { justify-content: space-between; }
  /* A lamp's track is its real color and a window's its slats, so the grip on them stays white. */
  .lamp { --grip: #ffffffd9; }
  /* The sky behind a door or shade is blue, and by day its slats are near white, as real ones are. By night the sky is a
   * calm night sky, deep blue and a little lighter at the horizon, darker than any leaf, and the leaf takes the theme's own
   * tone, its muted ink mixed into the surface, so no palette shows a foreign blue-gray door or a midday sky. */
  .window { --grip: #ffffffd9; --slat: 20px; --track: linear-gradient(light-dark(#b9dcf7, #0b1a30), light-dark(#e6f3fb, #1a3352)); --fill: repeating-linear-gradient(light-dark(#f4f1ea, color-mix(in srgb, var(--muted) 30%, var(--surface))) 0 calc(var(--slat) - 3px), light-dark(#d8d3c7, color-mix(in srgb, var(--muted) 18%, var(--surface))) 0 var(--slat)); }
  .window.entrance { --slat: 40px; }
  /* By day the drawing's slats are near white, as a real door or shade is; an edge in the theme's muted ink holds it on every
   * sheet. It is drawn inside, over the slats, since the sheet's scroll clips anything outside, and it takes no touch from the slider. */
  .window :global(.slide)::after { content: ''; position: absolute; inset: 0; border-radius: inherit; box-shadow: inset 0 0 0 2px color-mix(in srgb, var(--muted) 70%, var(--surface)); pointer-events: none; }
  /* By night the leaf's lower edge, where a part-open door or shade meets the dark sky, is drawn in the same edge color. */
  .window :global(.slide > i) { box-shadow: inset 0 -2px 0 light-dark(transparent, color-mix(in srgb, var(--muted) 70%, var(--surface))); }
  .sleeve { position: relative; display: grid; flex: none; align-self: center; place-items: center; width: 240px; height: 240px; border-radius: var(--inner); background: var(--high); color: var(--muted); }
  .sleeve :global(svg) { width: 40%; height: 40%; }
  .sleeve :global(.art) { position: absolute; inset: 0; height: 100%; }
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
    .told.fault { margin-block: -5px; padding-block: 5px; }
  }
  @media (max-width: 540px) { .device-focus { flex-direction: column; align-items: stretch; } .meter, .thermostat { align-self: center; } }
</style>
