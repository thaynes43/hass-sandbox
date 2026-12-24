<script lang="ts">
  import { onMount, untrack, type Snippet } from 'svelte'
  import { NOTHING } from '../core/thermostat-control.ts'
  import { connectThermostats, type Thermostats } from '../core/thermostat-connection.ts'
  import { fit, offers, reported, scale, step, type End } from '../core/thermostat.ts'
  import type { Entry } from '../core/view-model.ts'
  import { devicePress } from './device-press.ts'
  import KeyRows from './KeyRows.svelte'
  import Slider from './Slider.svelte'

  // The target, mode, preset and fan of one thermostat. Several keys in a row, or one slide, are one command, and
  // what was asked stands here at once. Where this display may not set it, the children stand in its place.
  let { entry, link, children }: { entry: Entry; link?: Thermostats; children: Snippet } = $props()

  const own = untrack(() => link) ?? connectThermostats()
  onMount(() => link ? undefined : own.close)
  const { asked: every, open } = own
  const asked = $derived($every[entry.key] ?? NOTHING)
  const names: Record<End, string> = { temperature: 'Target', low: 'Heat to', high: 'Cool to' }
  const limits = $derived(scale(entry))
  const target = $derived({ ...reported(entry), ...asked.target })
  const ends = $derived(limits ? Object.keys(target) as End[] : [])

  // By end, what stands under a finger. It is only shown.
  let draft: { end: End; value: number } | undefined = $state.raw()
  let lost = $state.raw(false)
  const wanted = (end: End) => draft?.end === end ? draft.value : target[end]!
  const degrees = (value: number) => `${Number(value.toFixed(1))}°`
  const share = (value: unknown) => limits && typeof value === 'number'
    ? Math.max(0, Math.min(1, (value - limits.min) / (limits.max - limits.min))) : -1
  const waits = $derived(Object.keys(asked.target).length + Object.keys(asked.choice).length > 0)
  const note = $derived(lost ? 'Not sent. Try again.' : asked.note || (waits ? 'Waiting for the thermostat…' : ''))

  const { press, move, cancel, keyPress, invoke } = devicePress()
  // For the reading that was under the finger, also when a newer one replaces it before the click.
  const nudge = (item: Entry, end: End, by: 1 | -1) => () => { lost = false; own.nudge(item, end, by) }
</script>

{#snippet key(act: () => void, text: string, id: string, off: boolean, name: string)}
  <button type="button" class="chip" data-testid={id} aria-label={name} disabled={off}
    onpointerdown={event => press(event, act)} onpointermove={move} onpointercancel={cancel} onblur={cancel}
    onkeydown={event => keyPress(event, act)} onclick={event => invoke(event, act)}>{text}</button>
{/snippet}

{#if $open.includes(entry.key)}
<div class="keys" data-testid="thermostat-{entry.key}">
  {#each ends as end (end)}
    {@const value = wanted(end)}
    {@const { min, max, step: size } = limits!}
    {@const doing = entry.attributes.hvac_action}
    <div class="target {end !== 'high' && doing === 'heating' ? 'warm' : end !== 'low' && doing === 'cooling' ? 'cool' : 'idle'}" style:--now={share(entry.attributes.current_temperature)}>
      <p><span class="muted">{names[end]}</span> <span class="wanted" data-testid="target-{end}">{degrees(value)}</span></p>
      {@render key(nudge(entry, end, -1), '−', `${end}-down`, step(limits!, target, end, -1) === undefined, `Lower ${names[end]} for ${entry.label}`)}
      <Slider level={{ enabled: true, pending: false, note: '', value: value / size, invoke: marks => own.place(entry, end, marks * size) }} of={entry.key + entry.state}
        shown={target[end]! / size} look="mark" min={min / size} max={max / size} testid="{end}-slide" text={degrees(value)} name="{names[end]} for {entry.label}"
        ondraft={(marks, why) => { draft = marks === null ? undefined : { end, value: fit(limits!, target, end, marks * size) }; lost = !!why }} />
      {@render key(nudge(entry, end, 1), '+', `${end}-up`, step(limits!, target, end, 1) === undefined, `Raise ${names[end]} for ${entry.label}`)}
    </div>
  {/each}
  <KeyRows rows={offers(entry).keys} of={entry.label} asked={asked.choice} press={(row, value) => { lost = false; own.choose(entry, row.op, value) }} />
  <p class="told muted" role="status">{note}</p>
</div>
{:else}
  {@render children()}
{/if}

<style>
  .keys { display: flex; flex-direction: column; gap: 10px; min-width: 0; }
  .target { display: flex; align-items: center; gap: 8px; }
  .target > p { flex: 0 0 118px; }
  .muted { display: block; min-height: 22px; font: 400 17px/22px var(--font); }
  .wanted { font: 500 34px/1.1 var(--font); letter-spacing: -.02em; }
  .warm { --tone: var(--warm); }
  .cool { --tone: var(--cool); }
  .idle { --tone: var(--high); }
  /* The track is warm while it heats, cool while it cools and the key's own quiet color while it waits. A palette
   * may give a tone a track of its own. The line on the track is the temperature now. */
  .target { --at-now: calc(8px + var(--now) * (100% - 16px)); --track: linear-gradient(to right, transparent calc(var(--at-now) - 2px), var(--ink) 0 calc(var(--at-now) + 2px), transparent 0), var(--toned, color-mix(in oklab, var(--tone) 38%, var(--high))); }
  button { flex: 0 0 64px; min-height: 64px; padding: 0; background: var(--high); font: 500 28px/1 var(--font); touch-action: pan-y; }
  button:disabled { opacity: .5; }
</style>
