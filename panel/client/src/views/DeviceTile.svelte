<script lang="ts">
  import { brightnessPercent, describe, type Entry } from '../core/view-model.ts'
  import type { DeviceControls } from '../core/device-controls.ts'
  import { detail, now } from '../shell/runtime.ts'
  import { deviceIcon } from './device-icons.ts'
  import { devicePress } from './device-press.ts'

  let { entry, controls }: { entry: Entry; controls?: DeviceControls } = $props()
  const reading = $derived(describe(entry, $now))
  const icon = $derived(deviceIcon(entry))
  const activation = $derived(entry.kind === 'scene' ? controls?.action(entry, 'activate') : undefined)
  const action = $derived(activation ?? controls?.power(entry))
  const unavailable = $derived(reading.tone === 'na' && !(activation && entry.state === 'unknown'))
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
  const { press, move, cancel, keyPress, invoke } = devicePress()
</script>

{#snippet symbol()}
  <span class="symbol" class:pending={action?.pending}>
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
    {#if !activation && action?.note}
      <span class="action-note" role="status">{action.note}</span>
    {/if}
  </span>
{/snippet}

<div class="device-tile" class:active class:warm class:fault class:unavailable class:controllable={!!action}
  class:metered={level !== null} data-tone={reading.tone} data-state={entry.state ?? 'unavailable'}>
  {#if level !== null}
    <span class="level" data-testid="level-{entry.key}" aria-hidden="true"><span style:width="{level}%"></span></span>
  {/if}
  {#if action}
    <button type="button" class="power" data-testid="entry-{entry.key}-{activation ? 'activate' : 'power'}"
      aria-label="{activation ? 'Run scene' : entry.state === 'on' ? 'Turn off' : 'Turn on'} {entry.label}"
      aria-pressed={activation ? undefined : entry.state === 'on'} aria-busy={action.pending}
      disabled={!action.enabled || action.pending}
      onpointerdown={event => press(event, action?.invoke)} onpointermove={move} onpointercancel={cancel}
      onkeydown={event => keyPress(event, action?.invoke)} onblur={cancel} onclick={event => invoke(event, action?.invoke)}>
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
    /* The power button and the leading cell of a single button use the same track. */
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
  button { position: relative; min-width: 0; min-height: 48px; text-align: left; border-radius: inherit; touch-action: pan-y; }
  .tile-detail { flex: 1; display: flex; align-items: center; padding: 4px 10px 4px 0; color: inherit; }
  .whole { display: grid; grid-template-columns: var(--icon-track) minmax(0, 1fr); }
  .power { display: grid; place-items: center; flex: 0 0 var(--icon-track); }
  .power:disabled { opacity: 1; cursor: default; }
  .power:disabled .symbol { opacity: .66; }
  .symbol { position: relative; justify-self: center; display: grid; place-items: center; width: 38px; height: 38px; font: 500 14px/1 var(--font);
    color: var(--muted); border-radius: 13px; background: color-mix(in srgb, var(--muted) 9%, transparent); }
  .symbol svg { width: 28px; height: 28px; overflow: visible; }
  .symbol path { fill: none; stroke: currentColor; stroke-width: 1.65; stroke-linecap: round; stroke-linejoin: round; }
  .symbol .filled { fill: currentColor; fill-rule: evenodd; stroke: none; }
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
  /* Only the confirmed portion gets the active tint. Keep both buttons above it. */
  .metered { background-color: var(--surface); }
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
    .tile-detail { padding-block: 3px; }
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
