<script lang="ts">
  import { brightnessPercent, describe, type Entry } from '../core/view-model.ts'
  import type { DeviceControls } from '../core/device-controls.ts'
  import { detail, now } from '../shell/runtime.ts'
  import { deviceIcon } from './device-icons.ts'

  let { entry, controls }: { entry: Entry; controls?: DeviceControls } = $props()
  const reading = $derived(describe(entry, $now))
  const icon = $derived(deviceIcon(entry))
  const power = $derived(controls?.power(entry))
  const unavailable = $derived(reading.tone === 'na')
  const fault = $derived(!unavailable && (['jammed', 'error', 'fault', 'problem'].includes(entry.state ?? '') ||
    (entry.state === 'on' && ['problem', 'smoke', 'gas', 'moisture', 'battery'].includes(String(entry.attributes.device_class)))))
  const active = $derived(!unavailable && !fault && (entry.kind === 'scene' ? false :
    ['on', 'playing', 'open', 'opening', 'closing', 'heat', 'cool', 'heat_cool', 'auto', 'unlocked'].includes(entry.state ?? '')))
  const warm = $derived(entry.kind === 'light' || entry.group === 'lights')

  // Retained attributes on an off or unavailable device must not imply a current output.
  const level = $derived.by(() => {
    if (entry.state !== 'on' || unavailable || fault) return null
    const raw = entry.kind === 'light' ? entry.attributes.brightness : entry.kind === 'fan' ? entry.attributes.percentage : null
    if (typeof raw !== 'number' && !(typeof raw === 'string' && /^\d+(?:\.\d+)?$/.test(raw))) return null
    const number = Number(raw)
    const max = entry.kind === 'light' ? 255 : 100
    return Number.isFinite(number) && number >= 0 && number <= max ? (entry.kind === 'light' ? brightnessPercent(number) : Math.round(number)) : null
  })
  const status = $derived((reading.glance || reading.value) +
    (level !== null ? ` · ${level}%` : reading.detail && ['light', 'fan', 'cover'].includes(entry.kind) ? ` · ${reading.detail}` : ''))
  const open = () => detail.set({ title: entry.label, key: entry.key })
  let pressed: (() => void) | undefined
  let captured = false
  let gesture: { x: number; y: number } | undefined
  const capture = () => { captured = true; pressed = power?.invoke }
  const cancel = () => { captured = true; pressed = undefined; gesture = undefined }
  const invoke = () => {
    const action = captured ? pressed : power?.invoke
    captured = false
    pressed = undefined
    gesture = undefined
    action?.()
  }
</script>

{#snippet symbol()}
  <span class="symbol" class:pending={power?.pending}>
    <svg viewBox="0 0 24 24" aria-hidden="true" data-device-icon={icon.name}><path d={icon.path} /></svg>
    {#if fault}<span class="issue" aria-hidden="true">!</span>{:else if unavailable}<span class="unavailable-mark" aria-hidden="true"></span>{/if}
  </span>
{/snippet}

{#snippet caption()}
  <span class="caption">
    <span class="name">{entry.label}</span>
    <span class="value">{status}</span>
    {#if power?.note}
      <span class="action-note" role="status">{power.note}</span>
    {:else if level !== null}
      <span class="level" data-testid="level-{entry.key}" aria-hidden="true"><span style:width="{level}%"></span></span>
    {/if}
  </span>
{/snippet}

<div class="device-tile" class:active class:warm class:fault class:unavailable class:controllable={!!power}
  data-tone={reading.tone} data-state={entry.state ?? 'unavailable'}>
  {#if power}
    <button type="button" class="power" data-testid="entry-{entry.key}-power"
      aria-label="{entry.state === 'on' ? 'Turn off' : 'Turn on'} {entry.label}"
      aria-pressed={entry.state === 'on'} aria-busy={power.pending}
      disabled={!power.enabled || power.pending}
      onpointerdown={event => { if (event.button === 0) { capture(); gesture = { x: event.clientX, y: event.clientY } } }}
      onpointermove={event => { if (gesture && Math.hypot(event.clientX - gesture.x, event.clientY - gesture.y) > 10) cancel() }}
      onpointercancel={cancel}
      onkeydown={event => { if (event.key === 'Enter' || event.key === ' ') { if (event.repeat) event.preventDefault(); else capture() } }}
      onfocus={() => { if (!gesture) { captured = false; pressed = undefined } }}
      onblur={cancel} onclick={invoke}>
      {@render symbol()}
    </button>
    <button type="button" class="tile-detail" data-testid="entry-{entry.key}" data-tone={reading.tone} onclick={open}>
      {@render caption()}
    </button>
  {:else}
    <button type="button" class="tile-detail whole" data-testid="entry-{entry.key}" data-tone={reading.tone} onclick={open}>
      {@render symbol()}{@render caption()}
    </button>
  {/if}
</div>

<style>
  .device-tile {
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
  button { min-width: 0; min-height: 48px; text-align: left; border-radius: inherit; touch-action: pan-y; }
  .tile-detail { flex: 1; display: flex; align-items: center; padding: 4px 10px 4px 4px; color: inherit; }
  .whole { gap: 7px; padding-left: 5px; }
  .power { display: grid; place-items: center; flex: 0 0 48px; min-width: 48px; min-height: 48px; padding: 0; margin-left: 2px; }
  .power:disabled { opacity: 1; cursor: default; }
  .power:disabled .symbol { opacity: .66; }
  .symbol { position: relative; flex: none; display: grid; place-items: center; width: 38px; height: 38px;
    color: var(--muted); border-radius: 13px; background: color-mix(in srgb, var(--muted) 9%, transparent); }
  .symbol svg { width: 27px; height: 27px; overflow: visible; }
  .symbol path { fill: none; stroke: currentColor; stroke-width: 1.65; stroke-linecap: round; stroke-linejoin: round; }
  .active .symbol { color: var(--device-accent); background: color-mix(in srgb, var(--device-accent) 14%, transparent); }
  .controllable .power:not(:disabled) .symbol { box-shadow: inset 0 0 0 1px color-mix(in srgb, currentColor 23%, transparent); }
  .caption { display: flex; flex: 1; flex-direction: column; min-width: 0; gap: 0; }
  .name { color: var(--ink); font: 500 clamp(15px, 1vw, 19px)/1.15 var(--font); overflow-wrap: anywhere; }
  .value { color: var(--muted); font: 400 clamp(14px, .9vw, 17px)/1.15 var(--font); overflow-wrap: anywhere; }
  .active .value { color: var(--device-accent); }
  .fault :is(.symbol, .value) { color: var(--on-error); }
  .action-note { color: var(--on-error); font: 400 12px/1.15 var(--font); overflow-wrap: anywhere; }
  .unavailable .symbol { background: transparent; color: var(--muted); opacity: .7; }
  .unavailable .value { font-style: italic; }
  .level { display: block; height: 2px; width: 100%; max-width: 100px; margin-top: 2px; border-radius: 3px;
    background: color-mix(in srgb, var(--device-accent) 17%, transparent); overflow: hidden; }
  .level > span { display: block; height: 100%; border-radius: inherit; background: var(--device-accent); }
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
    .tile-detail { padding-block: 3px; }
    .symbol { width: 34px; height: 34px; border-radius: 11px; }
    .symbol svg { width: 25px; height: 25px; }
    .name { font-size: clamp(14px, 1vw, 17px); }
    .value { font-size: clamp(13px, .9vw, 15px); }
    .level { margin-top: 1px; }
  }
  @media (min-height: 960px) {
    :global(.room:is([data-room='kitchen-dining'], [data-room='entrance'])) .whole { padding-inline: 14px; gap: 14px; }
    :global(.room:is([data-room='kitchen-dining'], [data-room='entrance'])) .symbol { width: 48px; height: 48px; border-radius: 50%; }
    :global(.room:is([data-room='kitchen-dining'], [data-room='entrance'])) .caption { gap: 3px; }
  }
</style>
