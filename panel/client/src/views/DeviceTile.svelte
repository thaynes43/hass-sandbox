<script module lang="ts">
  // The original's symbols, drawn here because only a room uses them.
  const DRAWN = {
    up: 'M12 4l8 8h-5v8H9v-8H4Z', down: 'M12 20l-8-8h5V4h6v8h5Z', stop: 'M6 6h12v12H6Z',
    play: 'M8 5v14l11-7Z', pause: 'M6 5h4v14H6ZM14 5h4v14h-4Z',
    volume: 'M3 9v6h4l5 5V4L7 9ZM16.5 12A4.5 4.5 0 0 0 14 8v8a4.5 4.5 0 0 0 2.5-4ZM14 3.2v2.1a7 7 0 0 1 0 13.4v2.1a9 9 0 0 0 0-17.6Z',
    tilt_open: 'M3 3h18v2H3ZM4 8h16v1.5H4Zm0 4h16v1.5H4Zm0 4h16v1.5H4Zm0 4h16v1.5H4Z',
    privacy: 'M3 3h18v2H3ZM4 6h16v3.4H4Zm0 4.2h16v3.4H4Zm0 4.2h16v3.4H4Zm0 4.2h16V22H4Z',
  }
  const PRESET = { tilt_open: 'Tilt Open', open: 'Open', privacy: 'Privacy', close: 'Close' }
  const SHADE = [['shade_open', 'up', 'Open'], ['shade_stop', 'stop', 'Stop'], ['shade_close', 'down', 'Close']] as const
</script>

<script lang="ts">
  import { describe, type Entry } from '../core/view-model.ts'
  import type { DeviceControls } from '../core/device-controls.ts'
  import type { Preset } from '../core/room-sections.ts'
  import { detail, now } from '../shell/runtime.ts'
  import { isShade, tileLevel } from './device-level.ts'
  import { deviceIcon } from './device-icons.ts'
  import { levelSlide, tileHold, tilePress, type Dial } from './room-gestures.ts'

  // `iconSwitch` is the original's one tile that is wired the other way round: its icon
  // switches and its name opens details. `span` is how many rows the tile takes.
  let { entry, controls, iconSwitch, presets, span }: {
    entry: Entry; controls?: DeviceControls; iconSwitch?: boolean; presets?: readonly Preset[]; span?: number
  } = $props()
  type Action = { enabled: boolean; pending: boolean; note: string; invoke(): void }
  // A scene that cannot run keeps an ordinary tile that opens its details.
  const offered = <T extends { enabled: boolean; pending: boolean }>(action?: T) => action?.enabled || action?.pending ? action : undefined
  const reading = $derived(describe(entry, $now))
  const icon = $derived(deviceIcon(entry))
  const activation = $derived(entry.kind === 'scene' ? offered(controls?.action(entry, 'activate')) : undefined)
  const on = $derived(entry.state === 'on')
  const power = $derived(controls?.power(entry))
  // A device with no reading has no opposite to ask for. Its whole tile opens details instead.
  const action = $derived(activation ?? (on || entry.state === 'off' ? power : undefined))
  const unavailable = $derived(reading.tone === 'na' && !(activation && entry.state === 'unknown'))
  const fault = $derived(!unavailable && (['jammed', 'error', 'fault', 'problem'].includes(entry.state ?? '') ||
    (entry.state === 'on' && ['problem', 'smoke', 'gas', 'moisture', 'battery'].includes(String(entry.attributes.device_class)))))
  const warm = $derived(entry.kind === 'light' || entry.group === 'lights')
  const shade = $derived(isShade(entry))

  // The original's own buttons: presets on a grouped shade, up, stop and down on
  // a single one, play or pause and the volume on a speaker.
  const scenes = $derived((presets ?? []).flatMap(({ entry: scene, button }) => {
    const run = controls?.action(scene, 'activate')
    return run ? [{ button, run }] : []
  }))
  const moves = $derived(!shade || scenes.length ? [] : SHADE.flatMap(([op, symbol, verb]) => {
    const run = controls?.action(entry, op)
    return run ? [{ op, symbol, verb, run }] : []
  }))
  const playback = $derived(controls?.playback(entry))
  const volume = $derived(controls?.volume(entry))
  let tuning = $state.raw(false)
  const loud = $derived(tuning && !!volume)
  const dial = $derived<Dial | undefined>(loud && controls ? { level: controls.volume, power: () => undefined, zero: true } : controls)
  const reported = $derived(loud ? volume!.value : tileLevel(entry))
  const adjusting = $derived(dial?.level(entry))
  const pending = $derived(!!action?.pending || !!adjusting?.pending)
  const note = $derived(power?.note || adjusting?.note || playback?.note ||
    [...scenes, ...moves].find(({ run }) => run.note && run.note !== 'Scene activated')?.run.note)
  let draft = $state.raw<number | null>(null)
  // What this tile asked for. It shows at once, worded as a request, until the
  // reading agrees or the command ends. A refusal brings the reading back.
  let goal = $state.raw<{ on: boolean; level?: number } | null>(null)
  const waiting = $derived(pending && goal && (goal.on !== on || (goal.level !== undefined && goal.level !== reported)) ? goal : null)
  const active = $derived(waiting && !loud ? waiting.on : !unavailable && !fault && (entry.kind === 'scene' ? false :
    ['on', 'playing', 'open', 'opening', 'closing', 'heat', 'cool', 'heat_cool', 'auto', 'unlocked'].includes(entry.state ?? '')))
  const level = $derived(draft ?? waiting?.level ?? (unavailable || fault || (!loud && waiting?.on === false) ? null : reported))
  const detailText = $derived(shade || level !== null ? (level === null ? '' : `${level}%`) :
    ['light', 'fan', 'cover'].includes(entry.kind) ? reading.detail : '')
  const status = $derived(draft !== null ? (draft || loud ? `Release for ${draft}%` : 'Release to turn off') :
    waiting ? (waiting.level !== undefined ? `Setting ${waiting.level}%…` : waiting.on ? 'Turning on…' : 'Turning off…') :
    loud ? `Volume ${reported}%` :
    (reading.glance || reading.value) + (detailText ? ` · ${detailText}` : ''))
  const humidity = $derived(entry.kind === 'climate' && !unavailable ? Number(entry.attributes.current_humidity ?? entry.attributes.humidity) : NaN)

  // The original tile: tap the name to switch, slide to set, tap the icon for
  // details. Hold anywhere for details too. Nothing is sent before the release.
  const open = () => detail.set({ title: entry.label, key: entry.key })
  const toggle = $derived.by(() => {
    if (!action?.enabled) return
    const { invoke } = action
    const next = activation ? null : { on: !on }
    return () => { goal = next; invoke() }
  })
  let tile: globalThis.HTMLElement
  let pressed = $state.raw<string>()
  const { press, move, cancel, keyPress, invoke, rest } = tilePress()
  const hold = tileHold()
  const slide = levelSlide(percent => draft = percent, percent => goal = { on: loud ? on : percent > 0, level: percent || loud ? percent : undefined })
  $effect(() => slide.check(entry, dial))
  $effect(() => () => { hold.stop(); slide.cancel() })
  $effect(() => {
    // An untouched volume slider closes itself.
    if (!loud || draft !== null || pending) return
    const timer = setTimeout(() => tuning = false, 8000)
    return () => clearTimeout(timer)
  })

  function down(event: globalThis.PointerEvent, part: string, run: (() => void) | undefined) {
    const { currentTarget } = event
    press(event, run, run !== open)
    slide.down(event, entry, dial, tile.getBoundingClientRect())
    hold.down(event, open, () => drop({ currentTarget } as unknown as globalThis.Event))
    pressed = part
  }
  function moved(event: globalThis.PointerEvent) {
    if (move(event)) pressed = undefined
    hold.move(event)
    slide.move(event)
  }
  function up(event: globalThis.PointerEvent) {
    pressed = undefined
    hold.stop()
    if (slide.up(event)) rest(event)
  }
  function drop(event: globalThis.Event) {
    pressed = undefined
    cancel(event)
    hold.stop()
    slide.cancel()
  }
</script>

{#snippet symbol()}
  <span class="symbol" class:pending>
    {#if activation}
      Run
    {:else}
      <svg viewBox="0 0 24 24" aria-hidden="true" data-device-icon={icon.name}><path class:filled={icon.filled} d={icon.path} /></svg>
    {/if}
    {#if fault}<span class="issue" aria-hidden="true">!</span>{:else if unavailable}<span class="unavailable-mark" aria-hidden="true"></span>{/if}
  </span>
{/snippet}

{#snippet caption()}
  <span class="caption">
    <span class="name">{entry.label}</span>
    {#if activation}
      <span class="value" role="status">{activation.pending ? 'Activating…' : activation.note || (entry.state === 'unknown' ? 'Ready' : status)}</span>
    {:else}
      <span class="value">{status}</span>
    {/if}
    {#if !activation && note}
      <span class="action-note" role="status">{note}</span>
    {/if}
  </span>
{/snippet}

{#snippet part(name: 'lead' | 'body' | 'whole')}
  {@const switches = !!action && (name === 'whole' || (name === 'lead') === !!iconSwitch)}
  {@const run = switches ? toggle : open}
  <button type="button" class="{name} {switches ? 'power' : 'tile-detail'}"
    data-testid="entry-{entry.key}{activation ? '-activate' : switches ? '-power' : ''}" data-tone={reading.tone}
    aria-label={activation ? `Run scene ${entry.label}` : switches ? `Turn ${on ? 'off' : 'on'} ${entry.label}` : name === 'whole' ? undefined : `${entry.label} details`}
    aria-pressed={switches && !activation ? on : undefined} aria-busy={switches ? action?.pending : undefined}
    disabled={switches && !toggle}
    onpointerdown={event => down(event, name, run)} onpointermove={moved} onpointerup={up}
    onpointercancel={drop} onblur={drop} onlostpointercapture={slide.lost} oncontextmenu={event => hold.menu(event, open)}
    onkeydown={event => keyPress(event, run)} onclick={event => invoke(event, run)}>
    {#if name !== 'body'}{@render symbol()}{/if}{#if name !== 'lead'}{@render caption()}{/if}
    {#if humidity >= 0 && humidity <= 100}<span class="aside"><b>{Math.round(humidity)}%</b> humidity</span>{/if}
  </button>
{/snippet}

{#snippet control(id: string, symbol: keyof typeof DRAWN, label: string, run: Omit<Action, 'note'>, words = '')}
  <button type="button" class="control" class:pressed={pressed === id} data-testid="entry-{entry.key}-{id}"
    aria-label={words ? `${words} ${entry.label}` : `${label} ${entry.label}`} aria-busy={run.pending}
    aria-pressed={id === 'volume' ? loud : undefined} disabled={!run.enabled}
    onpointerdown={event => { press(event, run.invoke, id === 'playback'); pressed = id }}
    onpointermove={event => { if (move(event)) pressed = undefined }} onpointerup={() => pressed = undefined}
    onpointercancel={drop} onblur={drop} oncontextmenu={event => event.preventDefault()}
    onkeydown={event => keyPress(event, run.invoke)} onclick={event => invoke(event, run.invoke)}>
    <svg viewBox="0 0 24 24" aria-hidden="true"><path d={DRAWN[symbol]} /></svg>{words}
  </button>
{/snippet}

<div bind:this={tile} class="device-tile" class:sliding={draft !== null} class:active class:warm class:fault class:unavailable
  class:metered={!!level || (shade && active)} class:tall={scenes.length > 0} style:--span={span}
  data-pressed={pressed} data-tone={reading.tone} data-state={entry.state ?? 'unavailable'}>
  {#if level !== null && level > 0}
    <span class="level" data-testid="level-{entry.key}" aria-hidden="true"><span style:width="{level}%"></span></span>
  {/if}
  <div class="main" class:sided={moves.length > 0}>
    {#if action && !activation}{@render part('lead')}{@render part('body')}{:else}{@render part('whole')}{/if}
    {#each moves as { op, symbol, verb, run } (op)}{@render control(op, symbol, verb, run)}{/each}
    {#if volume}{@render control('volume', 'volume', loud ? 'Close the volume of' : 'Set the volume of',
      { enabled: volume.enabled || loud, pending: volume.pending, invoke: () => tuning = !loud })}{/if}
    {#if playback}{@render control('playback', playback.operation, playback.operation === 'play' ? 'Play' : 'Pause', playback)}{/if}
  </div>
  {#if scenes.length}
    <div class="presets">
      {#each scenes as { button, run } (button)}
        {@render control(button, button === 'open' ? 'up' : button === 'close' ? 'down' : button, '', run, PRESET[button])}
      {/each}
    </div>
  {/if}
</div>

<style>
  .device-tile {
    /* The Kitchen's approved sizes for rows of 94 to 150px: 48px icon, 19 and 17px
       words. Lower rows get less and a room with few devices more. One room has
       one size, and the icon keeps one track in every kind of tile. */
    container-type: inline-size;
    --symbol: clamp(34px, var(--snap-step) * .51, max(2.5vw, var(--snap-step) * .3));
    --icon-track: calc(var(--symbol) + clamp(12px, var(--snap-step) * .3, 28px));
    --name: clamp(14px, var(--snap-step) * .205, max(1vw, var(--snap-step) * .125));
    --value: clamp(13px, var(--snap-step) * .18, max(.9vw, var(--snap-step) * .11));
    --row: calc(var(--snap-step) - 8px);
    position: relative;
    --device-accent: var(--primary);
    display: flex;
    flex-direction: column;
    grid-row: span var(--span, 1);
    min-width: 0;
    min-height: calc(var(--snap-step) * var(--span, 1) - 8px);
    margin-block: 4px;
    border-radius: min(var(--card), 17px);
    background: var(--surface);
    box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--line) 22%, transparent);
    color: var(--ink);
  }
  .main { display: flex; flex: 1; align-items: stretch; min-width: 0; border-radius: inherit; }
  .tall .main { flex: 0 0 auto; min-height: var(--row); }
  .warm { --device-accent: light-dark(#875005, #ffd08a); }
  .active {
    background: color-mix(in srgb, var(--device-accent) 13%, var(--surface));
    box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--device-accent) 17%, transparent);
  }
  .active[data-state='unlocked'] { --device-accent: var(--on-attention); }
  .fault { --device-accent: var(--on-error); background: color-mix(in srgb, var(--error) 48%, var(--surface)); }
  button { position: relative; display: flex; align-items: center; min-width: 0; min-height: 48px; color: inherit; text-align: left;
    border-radius: inherit; touch-action: pan-y; user-select: none; -webkit-touch-callout: none; }
  /* The whole tile shows a press, at once. Its text and neighbors stay still. */
  button:active:enabled { transform: none; }
  .body { flex: 1; padding: 0 8px 0 0; }
  .whole { flex: 1; display: grid; grid-template-columns: var(--icon-track) minmax(0, 1fr) auto; padding: 0 8px 0 0; }
  /* Three buttons leave less room for the words. The arrows already say it is a shade. */
  .sided .whole { padding-right: 0; }
  @container (max-width: 320px) {
    .sided .symbol { display: none; }
    .sided .whole { grid-template-columns: minmax(0, 1fr); padding-left: 14px; }
  }
  .lead { flex: 0 0 var(--icon-track); justify-content: center; }
  [data-pressed='lead']::after, [data-pressed='body']::after, [data-pressed='whole']::after {
    content: ''; position: absolute; inset: 0; border-radius: inherit; background: var(--ink); opacity: .12; pointer-events: none; }
  [data-pressed='lead']::after { right: auto; width: var(--icon-track); }
  .symbol { position: relative; justify-self: center; display: grid; place-items: center; width: var(--symbol); height: var(--symbol); font: 500 14px/1 var(--font);
    color: var(--muted); border-radius: 50%; background: color-mix(in srgb, var(--muted) 9%, transparent); }
  .symbol svg { width: max(25px, 58%); height: max(25px, 58%); overflow: visible; }
  .symbol path { fill: none; stroke: currentColor; stroke-width: 1.65; stroke-linecap: round; stroke-linejoin: round; }
  .symbol .filled { fill: currentColor; fill-rule: evenodd; stroke: none; }
  .active .symbol { color: var(--device-accent); background: color-mix(in srgb, var(--device-accent) 14%, transparent); }
  .caption { display: flex; flex: 1; flex-direction: column; min-width: 0; gap: clamp(0px, calc((var(--snap-step) - 62px) * .1), 4px); }
  .name { color: var(--ink); font: 500 var(--name)/1.15 var(--font); overflow-wrap: anywhere; }
  .value { color: var(--muted); font: 400 var(--value)/1.15 var(--font); overflow-wrap: anywhere; }
  .active .value { color: var(--device-accent); }
  .aside { color: var(--muted); font: 400 var(--value)/1.15 var(--font); text-align: right; }
  .aside b { display: block; color: var(--ink); font-size: 1.2em; font-weight: 500; }
  .fault :is(.symbol, .value) { color: var(--on-error); }
  .action-note { color: var(--on-error); font: 400 var(--value)/1.15 var(--font); overflow-wrap: anywhere; }
  /* Nothing to read or press here. Off keeps its white name and solid tile. */
  .unavailable { background: transparent; box-shadow: none; outline: 1px dashed color-mix(in srgb, var(--muted) 45%, transparent); outline-offset: -1px; }
  .unavailable .symbol { background: transparent; color: var(--muted); opacity: .7; }
  .unavailable .name { color: var(--muted); }
  .unavailable .value { font-style: italic; }
  /* Only the confirmed portion gets the active tint. Keep the buttons above it. */
  .metered { background-color: var(--surface); }
  .sliding { box-shadow: inset 0 0 0 2px var(--device-accent); }
  .metered .value { color: color-mix(in srgb, var(--device-accent) 72%, var(--ink)); }
  .level { position: absolute; inset: 0; border-radius: inherit; overflow: hidden; pointer-events: none; }
  .level > span { display: block; height: 100%; background: var(--primary); opacity: .2; }
  .warm .level > span { background: light-dark(#ffbd43, #ffab40); opacity: .26; }
  /* The button is the full height of the tile. Only its face is inset. */
  .control { flex: 0 0 clamp(48px, var(--snap-step) * .62, max(60px, var(--snap-step) * .32)); justify-content: center; gap: 6px; padding: 5px 2px; border-radius: 14px;
    background: color-mix(in srgb, var(--muted) 13%, transparent) content-box; font: 500 var(--value)/1.1 var(--font); }
  .control:last-child { margin-right: 3px; }
  .control svg { flex: none; width: calc(var(--value) + 9px); height: calc(var(--value) + 9px); fill: currentColor; }
  .control:disabled svg { opacity: .35; }
  .control[aria-pressed='true'], .control[aria-busy='true'] { color: var(--device-accent); }
  .control[aria-busy='true'] svg { opacity: 1; }
  .control.pressed { background-color: color-mix(in srgb, var(--ink) 30%, transparent); }
  .presets { position: relative; display: flex; flex: 1; align-items: center; gap: 6px; padding: 0 8px 8px; }
  .presets .control { flex: 1 1 auto; white-space: nowrap; height: 100%; max-height: 96px; margin: 0; padding: 0 4px; background-clip: border-box; }
  .presets .control:disabled { opacity: .5; }
  .issue { position: absolute; right: -2px; bottom: -2px; display: grid; place-items: center; width: 15px; height: 15px;
    border-radius: 50%; background: var(--on-error); color: var(--error); font: 700 11px/1 var(--font); }
  .unavailable-mark { position: absolute; right: 0; bottom: 1px; width: 10px; height: 10px; border-radius: 50%;
    background: var(--surface); box-shadow: 0 0 0 1px var(--muted); }
  .unavailable-mark::after { content: ''; position: absolute; width: 6px; height: 1px; background: var(--muted); top: 5px; left: 2px; }
  .pending { box-shadow: inset 0 0 0 2px var(--device-accent); }
  .pending::after { content: ''; position: absolute; inset: 2px; border: 1px dashed currentColor; border-radius: 50%; }
  :global([data-palette='glass']) .device-tile {
    background-image: linear-gradient(145deg, #fff1, transparent 46%, #97deed0b);
    box-shadow: inset 0 1px #fff3, inset 0 0 0 1px #b8dbff26;
  }
</style>
