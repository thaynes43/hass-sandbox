<script lang="ts">
  import { describe, type Entry } from '../core/view-model.ts'
  import type { DeviceControls } from '../core/device-controls.ts'
  import { detail, now } from '../shell/runtime.ts'
  import { isShade, tileLevel } from './device-level.ts'
  import { deviceIcon } from './device-icons.ts'
  import { devicePress } from './device-press.ts'
  import { levelSlide, REPEAT_MS, tileHold } from './room-gestures.ts'

  // The original's one tile that is wired the other way round: its icon switches and its name opens details.
  let { entry, controls, iconSwitch }: { entry: Entry; controls?: DeviceControls; iconSwitch?: boolean } = $props()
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
  const adjusting = $derived(controls?.level(entry))
  const pending = $derived(!!action?.pending || !!adjusting?.pending)
  const note = $derived(power?.note || adjusting?.note)
  let draft = $state.raw<number | null>(null)
  // What this tile asked for. It shows at once, worded as a request, until the
  // reading agrees or the command ends. A refusal brings the reading back.
  let goal = $state.raw<{ on: boolean; level?: number } | null>(null)
  const waiting = $derived(pending && goal && (goal.on !== on || (goal.level && goal.level !== tileLevel(entry))) ? goal : null)
  const active = $derived(waiting ? waiting.on : !unavailable && !fault && (entry.kind === 'scene' ? false :
    ['on', 'playing', 'open', 'opening', 'closing', 'heat', 'cool', 'heat_cool', 'auto', 'unlocked'].includes(entry.state ?? '')))
  const level = $derived(draft ?? waiting?.level ?? (unavailable || fault || waiting?.on === false ? null : tileLevel(entry)))
  const detailText = $derived(shade || level !== null ? (level === null ? '' : `${level}%`) :
    ['light', 'fan', 'cover'].includes(entry.kind) ? reading.detail : '')
  const status = $derived(draft !== null ? (draft ? `Release for ${draft}%` : 'Release to turn off') :
    waiting ? (waiting.level ? `Setting ${waiting.level}%…` : waiting.on ? 'Turning on…' : 'Turning off…') :
    (reading.glance || reading.value) + (detailText ? ` · ${detailText}` : ''))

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
  const { press, move, cancel, keyPress, invoke, rest } = devicePress(REPEAT_MS)
  const hold = tileHold()
  const slide = levelSlide(percent => draft = percent, percent => goal = { on: percent > 0, level: percent || undefined })
  $effect(() => slide.check(entry, controls))
  $effect(() => () => { hold.stop(); slide.cancel() })

  function down(event: globalThis.PointerEvent, part: string, run: (() => void) | undefined) {
    const { currentTarget } = event
    press(event, run, run !== open)
    slide.down(event, entry, controls, tile.getBoundingClientRect())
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
  </button>
{/snippet}

<div bind:this={tile} class="device-tile" class:sliding={draft !== null} class:active class:warm class:fault class:unavailable
  class:metered={level !== null || (shade && active)} data-pressed={pressed} data-tone={reading.tone} data-state={entry.state ?? 'unavailable'}>
  {#if level !== null && level > 0}
    <span class="level" data-testid="level-{entry.key}" aria-hidden="true"><span style:width="{level}%"></span></span>
  {/if}
  {#if action && !activation}{@render part('lead')}{@render part('body')}{:else}{@render part('whole')}{/if}
</div>

<style>
  .device-tile {
    /* The icon button and the leading cell of a single button use the same track. */
    --icon-track: 56px;
    position: relative;
    --device-accent: var(--primary);
    display: flex;
    align-items: stretch;
    min-width: 0;
    min-height: calc(var(--snap-step) - 8px);
    margin-block: 4px;
    border-radius: min(var(--card), 17px);
    background: var(--surface);
    box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--line) 22%, transparent);
    color: var(--ink);
  }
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
  .body { flex: 1; padding: 4px 10px 4px 0; }
  .whole { flex: 1; display: grid; grid-template-columns: var(--icon-track) minmax(0, 1fr); padding: 4px 10px 4px 0; }
  .lead { flex: 0 0 var(--icon-track); justify-content: center; }
  [data-pressed]::after { content: ''; position: absolute; inset: 0; border-radius: inherit; background: var(--ink); opacity: .12; pointer-events: none; }
  [data-pressed='lead']::after { right: auto; width: var(--icon-track); }
  .symbol { position: relative; justify-self: center; display: grid; place-items: center; width: 38px; height: 38px; font: 500 14px/1 var(--font);
    color: var(--muted); border-radius: 13px; background: color-mix(in srgb, var(--muted) 9%, transparent); }
  .symbol svg { width: 28px; height: 28px; overflow: visible; }
  .symbol path { fill: none; stroke: currentColor; stroke-width: 1.65; stroke-linecap: round; stroke-linejoin: round; }
  .symbol .filled { fill: currentColor; fill-rule: evenodd; stroke: none; }
  .active .symbol { color: var(--device-accent); background: color-mix(in srgb, var(--device-accent) 14%, transparent); }
  .caption { display: flex; flex: 1; flex-direction: column; min-width: 0; gap: 0; }
  .name { color: var(--ink); font: 500 clamp(15px, 1vw, 19px)/1.15 var(--font); overflow-wrap: anywhere; }
  .value { color: var(--muted); font: 400 clamp(14px, .9vw, 17px)/1.15 var(--font); overflow-wrap: anywhere; }
  .active .value { color: var(--device-accent); }
  .fault :is(.symbol, .value) { color: var(--on-error); }
  .action-note { color: var(--on-error); font: 400 12px/1.15 var(--font); overflow-wrap: anywhere; }
  .unavailable .symbol { background: transparent; color: var(--muted); opacity: .7; }
  .unavailable .value { font-style: italic; }
  /* Only the confirmed portion gets the active tint. Keep both buttons above it. */
  .metered { background-color: var(--surface); }
  .sliding { box-shadow: inset 0 0 0 2px var(--device-accent); }
  .metered .value { color: color-mix(in srgb, var(--device-accent) 72%, var(--ink)); }
  .level { position: absolute; inset: 0; border-radius: inherit; overflow: hidden; pointer-events: none; }
  .level > span { display: block; height: 100%; background: var(--primary); opacity: .2; }
  .warm .level > span { background: light-dark(#ffbd43, #ffab40); opacity: .26; }
  .issue { position: absolute; right: -2px; bottom: -2px; display: grid; place-items: center; width: 15px; height: 15px;
    border-radius: 50%; background: var(--on-error); color: var(--error); font: 700 11px/1 var(--font); }
  .unavailable-mark { position: absolute; right: 0; bottom: 1px; width: 10px; height: 10px; border-radius: 50%;
    background: var(--surface); box-shadow: 0 0 0 1px var(--muted); }
  .unavailable-mark::after { content: ''; position: absolute; width: 6px; height: 1px; background: var(--muted); top: 5px; left: 2px; }
  .pending { box-shadow: inset 0 0 0 2px var(--device-accent); }
  .pending::after { content: ''; position: absolute; inset: 2px; border: 1px dashed currentColor; border-radius: 11px; }
  :global([data-palette='glass']) .device-tile {
    background-image: linear-gradient(145deg, #fff1, transparent 46%, #97deed0b);
    box-shadow: inset 0 1px #fff3, inset 0 0 0 1px #b8dbff26;
  }
  @media (max-height: 820px) {
    .body, .whole { padding-block: 3px; }
    .symbol { width: 34px; height: 34px; border-radius: 11px; }
    .symbol svg { width: 25px; height: 25px; }
    .name { font-size: clamp(14px, 1vw, 17px); }
    .value { font-size: clamp(13px, .9vw, 15px); }
  }
  @media (min-height: 960px) {
    :global(.room:is([data-room='kitchen-dining'], [data-room='entrance'])) .device-tile { --icon-track: 76px; }
    :global(.room:is([data-room='kitchen-dining'], [data-room='entrance'])) .symbol { width: 48px; height: 48px; border-radius: 50%; }
    :global(.room:is([data-room='kitchen-dining'], [data-room='entrance'])) .caption { gap: 3px; }
  }
</style>
