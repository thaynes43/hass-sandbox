<script module lang="ts">
  /** Each button's symbol and word. A path is drawn as it is; the other symbols come from the panel's own set. */
  const LOOK: Record<string, [symbol: string, verb: string]> = {
    shade_open: ['entry-up', 'Open'], shade_stop: ['entry-stop', 'Stop'], shade_close: ['entry-down', 'Close'],
    tilt_open: ['M4 4h16M4 9h16M4 14h16M4 19h16', 'Tilt Open'], open: ['entry-up', 'Open'], privacy: ['M4 4h16v16H4ZM4 9h16M4 14h16', 'Privacy'], close: ['entry-down', 'Close'],
    volume: ['M4 9h4l5-4v14l-5-4H4ZM16.5 9a4.5 4.5 0 0 1 0 6M19 6.5a8 8 0 0 1 0 11', 'Volume of'], play: ['play', 'Play'], pause: ['pause', 'Pause'],
  }
</script>

<script lang="ts">
  import { describe, type Entry } from '../core/view-model.ts'
  import type { DeviceControls } from '../core/device-controls.ts'
  import { deviceKeys } from '../core/device-keys.ts'
  import type { Preset } from '../core/room-sections.ts'
  import Icon from '../shell/Icon.svelte'
  import { detail, now } from '../shell/runtime.ts'
  import { isShade, tileLevel } from './device-level.ts'
  import { deviceIcon } from './device-icons.ts'
  import Photo from './Photo.svelte'
  import { levelSlide, notSent, tileHold, tilePress, type Dial } from './room-gestures.ts'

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
  // The viewer build has no controls, so it leaves the switch, the slide and the buttons out.
  const activation = $derived(import.meta.env.VITE_PANEL_CONTROLS === '1' && entry.kind === 'scene' ? offered(controls?.action(entry, 'activate')) : undefined)
  const on = $derived(entry.state === 'on')
  const power = $derived(import.meta.env.VITE_PANEL_CONTROLS === '1' ? controls?.power(entry) : undefined)
  // A device with no reading has no opposite to ask for. Its whole tile opens details instead.
  const action = $derived(activation ?? (on || entry.state === 'off' ? power : undefined))
  const unavailable = $derived(reading.tone === 'na' && !(activation && entry.state === 'unknown'))
  const fault = $derived(!unavailable && (entry.pending === 'error' || ['jammed', 'error', 'fault', 'problem'].includes(entry.state ?? '') ||
    (entry.state === 'on' && ['problem', 'smoke', 'gas', 'moisture', 'battery'].includes(String(entry.attributes.device_class)))))
  const warm = $derived(entry.kind === 'light' || entry.group === 'lights')
  const shade = $derived(isShade(entry))

  // The original's own buttons: presets on a grouped shade, up, stop and down on
  // a single one, play or pause and the volume on a speaker.
  const button = (id: string, run?: Action, look = id, on?: boolean) => run ? [{ id, run, on, look: LOOK[look] }] : []
  const scenes = $derived(import.meta.env.VITE_PANEL_CONTROLS === '1' ? (presets ?? []).flatMap(preset => button(preset.button, controls?.action(preset.entry, 'activate'))) : [])
  // Or the keys that the gateway describes for the tile, such as the tilt of a single shade.
  const described = $derived(import.meta.env.VITE_PANEL_CONTROLS === '1' ? deviceKeys(controls, entry) : undefined)
  const lower = $derived(scenes.length || !described || span! < 2 ? scenes : described.rows.filter(row => row.tile).flatMap(row => row.all.map(([id, verb, more]) => ({
    id, on: more!.on, look: [more!.draw!, verb] as [string, string], run: { enabled: !more!.off, pending: id in described.asked, note: '', invoke() {
      told = more!.tell && { say: more!.tell, at: place }
      described.press(row, id, more)
    } },
  }))))
  // What the pressed key says of its way there, until the device reports another place.
  let told = $state.raw<'' | { say: string; at: string }>()
  const place = $derived(`${entry.state} ${entry.attributes.current_position}`)
  const volume = $derived(import.meta.env.VITE_PANEL_CONTROLS === '1' ? controls?.volume(entry) : undefined)
  let tuning = $state.raw(false)
  const loud = $derived(tuning && !!volume)
  const side = $derived.by(() => {
    if (import.meta.env.VITE_PANEL_CONTROLS !== '1') return []
    const playback = controls?.playback(entry)
    return [
      ...(shade && !scenes.length ? (['shade_open', 'shade_stop', 'shade_close'] as const).flatMap(op => button(op, controls?.action(entry, op))) : []),
      ...button('volume', volume && { ...volume, enabled: volume.enabled || loud, invoke: () => tuning = !loud }, 'volume', loud),
      ...lower.length ? [] : button('playback', playback, playback?.operation),
    ]
  })
  // A tile that fills two rows has a second row for its keys, also when the gateway describes none for it.
  const row = $derived(lower.length || span! < 2 ? lower : side)
  const beside = $derived(row === side ? [] : side)
  // While a shade's Stop waits for its answer its other keys are off, and that needs a word, as at the garage.
  const stopping = $derived(import.meta.env.VITE_PANEL_CONTROLS === '1' && shade && side.some(({ id, run }) => id === 'shade_stop' && run.pending))
  const dial = $derived<Dial | undefined>(loud && controls ? { level: controls.volume, power: () => undefined, zero: true } : controls)
  const reported = $derived(loud ? volume!.value : tileLevel(entry))
  const adjusting = $derived(dial?.level(entry))
  // A lock also moves without a command from this display.
  const pending = $derived(!!action?.pending || !!adjusting?.pending || ['locking', 'unlocking'].includes(entry.pending ?? ''))
  let lost = $state.raw('') // why the last slide sent nothing
  const note = $derived(lost || power?.note || adjusting?.note || described?.note ||
    [...lower, ...side].find(({ run }) => run.note && run.note !== 'Scene activated')?.run.note)
  let draft = $state.raw<number | null>(null)
  // What this tile asked for. It shows at once, worded as a request, until the
  // reading agrees or the command ends. A refusal brings the reading back.
  let goal = $state.raw<{ on: boolean; level?: number } | null>(null)
  const waiting = $derived(pending && goal && (goal.on !== on || (goal.level !== undefined && goal.level !== reported)) ? goal : null)
  const active = $derived(waiting && !loud ? waiting.on : !unavailable && !fault && (entry.kind === 'scene' ? false :
    ['on', 'playing', 'open', 'opening', 'closing', 'heat', 'cool', 'heat_cool', 'auto', 'unlocked'].includes(entry.state ?? '')))
  const level = $derived(draft ?? waiting?.level ?? (unavailable || fault || (!loud && waiting?.on === false) ? null : reported))
  // Down, a shade says how far its slats are open: no light comes in at 0, and most of it at 100.
  const slats = $derived(shade && level === 0 && entry.details?.tilt || 0)
  const detailText = $derived(slats > 0 ? `Tilt ${slats}%` : shade || level !== null ? (level === null ? '' : `${level}%`) :
    entry.pending || ['light', 'fan', 'cover'].includes(entry.kind) ? reading.detail : '')
  // A speaker with a track says which, as the original's card does.
  const playing = $derived(entry.kind === 'media_player' && reading.title !== entry.label && /^(playing|paused|buffering)$/.test(entry.state ?? ''))
  const status = $derived(draft !== null ? (draft || loud ? `Release for ${draft}%` : 'Release to turn off') :
    stopping ? 'Waiting for response…' : waiting ? (waiting.level !== undefined ? `Setting ${waiting.level}%…` : waiting.on ? 'Turning on…' : 'Turning off…') :
    loud ? `Volume ${reported}%` : told && told.at === place && !note ? told.say :
    playing ? [entry.state !== 'playing' && reading.value, reading.title, entry.attributes.media_artist].filter(Boolean).join(' · ') :
    (reading.glance || reading.value) + (detailText ? ` · ${detailText}` : ''))
  const humidity = $derived(entry.kind === 'climate' && !unavailable ? Number(entry.attributes.current_humidity ?? entry.attributes.humidity) : NaN)

  // The original tile: tap the name to switch, slide to set, tap the icon for
  // details. Hold anywhere for details too. Nothing is sent before the release.
  const open = () => detail.set({ title: entry.label, key: entry.key })
  const toggle = $derived.by(() => {
    if (import.meta.env.VITE_PANEL_CONTROLS !== '1' || !action?.enabled) return
    const { invoke } = action
    const next = activation ? null : { on: !on }
    return () => { goal = next; invoke() }
  })
  let tile: globalThis.HTMLElement
  let pressed = $state.raw<string>()
  const { press, move, cancel, keyPress, invoke, rest } = tilePress()
  const hold = tileHold()
  const slide = import.meta.env.VITE_PANEL_CONTROLS === '1' ? levelSlide((percent, why) => { draft = percent; lost = why ? notSent(why, entry, controls) : '' }, percent => goal = { on: loud ? on : percent > 0, level: percent || loud ? percent : undefined }) : undefined!
  $effect(() => { if (import.meta.env.VITE_PANEL_CONTROLS === '1') slide.check(entry, dial) })
  // Left alone, Chromium takes the end of a quick slide for a fling and the next tap, on any button,
  // for the finger that stops it: no click follows. It must not be passive, so it is not in the markup.
  $effect(() => { if (import.meta.env.VITE_PANEL_CONTROLS === '1') tile.addEventListener('touchmove', event => { if (draft !== null) event.preventDefault() }, { passive: false }) })
  $effect(() => () => { hold.stop(); if (import.meta.env.VITE_PANEL_CONTROLS === '1') slide.cancel() })
  $effect(() => {
    // It stays as long as the word on a refused command does.
    if (import.meta.env.VITE_PANEL_CONTROLS !== '1' || !lost) return
    if (pending) return void (lost = '') // a newer command was sent
    const timer = setTimeout(() => lost = '', 5000)
    return () => clearTimeout(timer)
  })
  $effect(() => {
    if (import.meta.env.VITE_PANEL_CONTROLS !== '1' || !told) return
    if (stopping) return void (told = '') // it is not on that way any more
    const timer = setTimeout(() => told = '', 30_000)
    return () => clearTimeout(timer)
  })
  $effect(() => {
    // An untouched volume slider closes itself.
    if (import.meta.env.VITE_PANEL_CONTROLS !== '1' || !loud || draft !== null || pending) return
    const timer = setTimeout(() => tuning = false, 8000)
    return () => clearTimeout(timer)
  })

  function down(event: globalThis.PointerEvent, part: string, run: (() => void) | undefined) {
    const { currentTarget } = event
    press(event, run, run !== open)
    if (import.meta.env.VITE_PANEL_CONTROLS === '1') slide.down(event, entry, dial, tile.getBoundingClientRect())
    hold.down(event, open, () => drop({ currentTarget } as unknown as globalThis.Event))
    pressed = part
  }
  function moved(event: globalThis.PointerEvent) {
    if (move(event)) pressed = undefined
    hold.move(event)
    if (import.meta.env.VITE_PANEL_CONTROLS === '1') slide.move(event)
  }
  function up(event: globalThis.PointerEvent) {
    pressed = undefined
    hold.stop()
    if (import.meta.env.VITE_PANEL_CONTROLS !== '1') return
    slide.check(entry, dial)
    if (slide.up(event)) rest(event)
  }
  function drop(event: globalThis.Event) {
    pressed = undefined
    cancel(event)
    hold.stop()
    if (import.meta.env.VITE_PANEL_CONTROLS === '1') slide.cancel('broken')
  }
</script>

{#snippet symbol()}
  <span class="symbol" class:pending>
    {#if import.meta.env.VITE_PANEL_CONTROLS === '1' && activation}
      Run
    {:else}
      <svg viewBox="0 0 24 24" aria-hidden="true" data-device-icon={icon.name}><path class:filled={icon.filled} d={icon.path} /></svg>
      {#if entry.art}<Photo keep of={entry.key} revision={entry.art} />{/if}
    {/if}
    {#if fault}<span class="issue" aria-hidden="true">!</span>{:else if unavailable}<span class="unavailable-mark" aria-hidden="true"></span>{/if}
  </span>
{/snippet}

{#snippet caption()}
  <!-- A note lies over the words, which keep their room: below them, a low tile would grow and push the others down.
       Of a lock or a door both are said. -->
  {@const both = !shade && /^(lock|cover)$/.test(entry.kind)}
  {@const over = import.meta.env.VITE_PANEL_CONTROLS === '1' && !activation && !both && draft === null && note}
  <span class="caption">
    <span class:under={over}>
      <span class="name">{entry.label}</span>
      {#if import.meta.env.VITE_PANEL_CONTROLS === '1' && activation}
        <span class="value" role="status">{activation.pending ? 'Activating…' : activation.note || (entry.state === 'unknown' ? 'Ready' : status)}</span>
      {:else}
        <span class="value" class:clamp2={playing}>{status}</span>
      {/if}
      {#if import.meta.env.VITE_PANEL_CONTROLS === '1' && both && note}<span class="action-note" role="status">{note}</span>{/if}
    </span>
    {#if over}<span><span class="name">{entry.label}</span><span class="action-note clamp2" role="status">{over}</span></span>{/if}
  </span>
{/snippet}

{#snippet part(name: 'lead' | 'body' | 'whole')}
  {@const switches = import.meta.env.VITE_PANEL_CONTROLS === '1' && !!action && (name === 'whole' || (name === 'lead') === !!iconSwitch)}
  {@const run = switches ? toggle : open}
  <button type="button" class="{name} {switches ? 'power' : 'tile-detail'}"
    data-testid="entry-{entry.key}{activation ? '-activate' : switches ? '-power' : ''}" data-tone={reading.tone}
    aria-label={activation ? `Run scene ${entry.label}` : switches ? `Turn ${on ? 'off' : 'on'} ${entry.label}` : name === 'whole' ? undefined : `${entry.label} details`}
    aria-pressed={switches && !activation ? on : undefined} aria-busy={switches ? action?.pending : undefined}
    disabled={switches && !toggle}
    onpointerdown={event => down(event, name, run)} onpointermove={moved} onpointerup={up}
    onpointercancel={drop} onblur={drop} onlostpointercapture={import.meta.env.VITE_PANEL_CONTROLS === '1' ? slide.lost : undefined} oncontextmenu={event => hold.menu(event, open)}
    onkeydown={event => keyPress(event, run)} onclick={event => invoke(event, run)}>
    {#if name !== 'body'}{@render symbol()}{/if}{#if name !== 'lead'}{@render caption()}{/if}
    {#if humidity >= 0 && humidity <= 100}<span class="aside"><b>{Math.round(humidity)}%</b> humidity</span>{/if}
  </button>
{/snippet}

{#snippet control({ id, run, on, look: [symbol, verb] }: ReturnType<typeof button>[number], words?: string)}
  <button type="button" class="control" class:pressed={pressed === id} data-testid="entry-{entry.key}-{id}"
    aria-label="{verb} {entry.label}" aria-busy={run.pending} aria-pressed={on} disabled={!run.enabled}
    onpointerdown={event => { press(event, run.invoke, /^p/.test(id) || id === 'key_mute'); pressed = id }}
    onpointermove={event => { if (move(event)) pressed = undefined }} onpointerup={() => pressed = undefined}
    onpointercancel={drop} onblur={drop} oncontextmenu={event => event.preventDefault()}
    onkeydown={event => keyPress(event, run.invoke)} onclick={event => invoke(event, run.invoke)}>
    {#if symbol[0] === 'M'}<svg viewBox="0 0 24 24" aria-hidden="true"><path d={symbol} /></svg>{:else}<Icon name={symbol} />{/if}{words}
  </button>
{/snippet}

<div bind:this={tile} class="device-tile" class:sliding={draft !== null} class:active class:warm class:fault class:unavailable class:gone={entry.gone}
  class:metered={!!level || (shade && active)} class:tall={row.length > 0} style:--span={span}
  data-pressed={pressed} data-tone={reading.tone} data-state={entry.state ?? 'unavailable'}>
  {#if level !== null && level > 0}
    <span class="level" data-testid="level-{entry.key}" aria-hidden="true"><span style:width="{level}%"></span></span>
  {/if}
  <div class="main" class:sided={beside.length > 2}>
    {#if import.meta.env.VITE_PANEL_CONTROLS === '1' && action && !activation}{@render part('lead')}{@render part('body')}{:else}{@render part('whole')}{/if}
    {#if import.meta.env.VITE_PANEL_CONTROLS === '1'}{#each beside as item (item.id)}{@render control(item)}{/each}{/if}
  </div>
  {#if import.meta.env.VITE_PANEL_CONTROLS === '1' && row.length}
    <div class="presets">
      {#each row as item, at (at)}{@render control(item, row === lower && (scenes.length || row.length < 3) ? item.look[1] : '')}{/each}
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
    --icon-track: calc(var(--symbol) + clamp(14px, min(var(--snap-step) * .3, 2.2vw - 14px), 28px));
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
  .warm { --device-accent: var(--lit); }
  .active {
    background: color-mix(in srgb, var(--device-accent) 13%, var(--surface));
    box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--device-accent) 17%, transparent);
  }
  .active[data-state='unlocked'] { --device-accent: var(--on-attention); }
  .fault { --device-accent: var(--on-error); background: color-mix(in srgb, var(--error) 48%, var(--surface)); }
  button { position: relative; display: flex; align-items: center; min-width: 0; min-height: 48px; color: inherit; text-align: left;
    border-radius: inherit; touch-action: pan-y; user-select: none; -webkit-touch-callout: none; }
  /* The whole tile shows a press, at once. Its text and neighbors stay still. */
  button:active:enabled { transform: none; box-shadow: none; }
  .body { flex: 1; padding: 0 8px 0 0; }
  .whole { flex: 1; display: grid; grid-template-columns: var(--icon-track) minmax(0, 1fr) auto; padding: 0 8px 0 0; }
  /* Three buttons leave less room for the words. In a high row, with its large words, the buttons give way until
     a word such as Bathroom or Unavailable fits whole. They are the same for every state, so none moves under a finger. */
  .sided .whole { min-width: calc(var(--icon-track) + var(--name) * 4.6); padding-right: 0; }
  .lead { flex: 0 0 var(--icon-track); justify-content: center; }
  [data-pressed='lead']::after, [data-pressed='body']::after, [data-pressed='whole']::after {
    content: ''; position: absolute; inset: 0; border-radius: inherit; background: var(--ink); opacity: .12; pointer-events: none; }
  [data-pressed='lead']::after { right: auto; width: var(--icon-track); }
  .symbol { position: relative; justify-self: center; display: grid; place-items: center; width: var(--symbol); height: var(--symbol); font: 500 14px/1 var(--font);
    color: var(--muted); border-radius: 50%; background: color-mix(in srgb, var(--muted) 9%, transparent); }
  .symbol svg { width: max(25px, 58%); height: max(25px, 58%); overflow: visible; }
  .symbol path { fill: none; stroke: currentColor; stroke-width: 1.65; stroke-linecap: round; stroke-linejoin: round; }
  .symbol :global(.art) { position: absolute; inset: 0; height: 100%; border-radius: 50%; }
  .symbol .filled { fill: currentColor; fill-rule: evenodd; stroke: none; }
  .active .symbol { color: var(--device-accent); background: color-mix(in srgb, var(--device-accent) 14%, transparent); }
  .caption { display: grid; flex: 1; align-items: center; min-width: 0; }
  .caption > span { display: flex; flex-direction: column; grid-area: 1 / 1; min-width: 0; gap: clamp(0px, calc((var(--snap-step) - 62px) * .1), 4px); }
  .under { visibility: hidden; }
  .under + span .name { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .name { color: var(--ink); font: 500 var(--name)/1.15 var(--font); overflow-wrap: anywhere; }
  .value { color: var(--muted); font: 400 var(--value)/1.15 var(--font); overflow-wrap: anywhere; }
  .active .value { color: var(--device-accent); }
  .aside { color: var(--muted); font: 400 var(--value)/1.15 var(--font); text-align: right; }
  .aside b { display: block; color: var(--ink); font-size: 1.2em; font-weight: 500; }
  .fault :is(.symbol, .value) { color: var(--on-error); }
  .action-note { color: var(--on-error); font: 400 var(--value)/1.15 var(--font); overflow-wrap: anywhere; }
  /* A palette with solid faults fills a faulted tile with its error color, and every word on it is on-error.
   * Its on-error is light, so a note on an ordinary tile takes the error color in light mode. */
  @container style(--faults: solid) {
    .fault { background: var(--error); box-shadow: none; }
    .fault :is(.name, .aside, .aside b, .action-note) { color: var(--on-error); }
    .action-note { color: light-dark(var(--error), var(--on-error)); }
  }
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
  .warm .level > span { background: var(--glow); opacity: .26; }
  /* The button is the full height of the tile. Only its face is inset. */
  .control { flex: 0 1 clamp(48px, var(--snap-step) * .62, max(60px, var(--snap-step) * .32)); min-width: 48px; justify-content: center; gap: 6px; padding: 5px 2px; border-radius: 14px;
    background: color-mix(in srgb, var(--muted) 13%, transparent) content-box; font: 500 var(--value)/1.1 var(--font); }
  /* Beside its icon, a narrow tile keeps the words whole with the smallest full target, and beside three with its smallest words. */
  @container (max-width: 320px) { .control { flex-basis: 48px; } .sided { --name: 14px; --value: 13px; } }
  .control:last-child { margin-right: 3px; }
  .control :global(svg) { width: calc(var(--value) + 9px); height: calc(var(--value) + 9px); stroke-width: 2.2; }
  .control:disabled :global(svg) { opacity: .35; }
  .control[aria-pressed='true'], .control[aria-busy='true'] { color: var(--device-accent); }
  .control[aria-busy='true'] :global(svg) { opacity: 1; }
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
