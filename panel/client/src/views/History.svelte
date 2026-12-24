<script lang="ts">
  import type { Entry } from '../core/view-model.ts'
  import { foreground, session } from '../shell/runtime.ts'
  import BoardFrame from './BoardFrame.svelte'

  // What one device did in the last 24 hours. The gateway sends it drawn and worded, so this only shows it.
  // For a display that only looks it has measured values alone. Of anything else nothing shows here.
  // `plain` is the line of the last three, for a tile that says the rest and gives it its place. `title` heads one of several.
  // `few` is for a sheet that stands in the middle: it has its height before the answer, so nothing moves.
  // An answer without bars leaves their place empty: an empty bar would say that nothing happened.
  let { entry, few, plain, title }: { entry: Entry; few?: boolean; plain?: boolean; title?: string } = $props()

  interface Picture {
    note: string; line?: string[]; bars?: [left: number, width: number, fill: string, word: string, ink: string][]
    marks?: [place: number, hour: string][]; points?: [end: number, text: string][]; rows?: [fill: string, word: string, when: string][]
  }
  const live = session.state
  const epoch = $derived($live.phase === 'live' && $live.requestedViewId === $live.viewId ? $live.epoch : null)
  const path = $derived(`./assets/room-history/${entry.key}/${plain ? 3 : 24}`)
  // A change is read at once. A number changes all the time and waits for the next minute.
  const told = $derived(!entry.attributes.unit_of_measurement)
  const word = $derived(told && `${entry.state} ${entry.attributes.hvac_action}`)
  let picture = $state.raw<Picture | null>()
  let shown = ''

  $effect(() => {
    void word
    const asked = path
    const headers = { 'X-Panel-Epoch': String(epoch) }
    if (!$foreground || !epoch) return
    if (shown !== asked) picture = undefined
    shown = asked
    const stop = new globalThis.AbortController()
    const load = () => fetch(asked, { headers, signal: stop.signal }).then(reply => reply.status === 404 ? null : reply.json()).catch(() => {
      // The last picture stays, and says that it is not the latest.
      return { ...picture, note: 'The history did not load. The panel tries again in a minute.' }
    }).then(found => { if (!stop.signal.aborted) picture = found })
    void load()
    const timer = globalThis.setInterval(load, 60_000)
    return () => { stop.abort(); globalThis.clearInterval(timer) }
  })

  let more = $state.raw(0)
  const count = $derived(more + (few ? 3 : 12))
  let touched = $state.raw(-1)
  let rest: ReturnType<typeof setTimeout>
  // It stays long enough to be read.
  function touch(event: globalThis.PointerEvent & { currentTarget: globalThis.Element }) {
    touched = event.offsetX / event.currentTarget.clientWidth * 100
    clearTimeout(rest)
    rest = setTimeout(() => { touched = -1 }, 8000)
  }
  // Of a thermostat a display that only looks gets the temperature alone. An empty bar would say that it rested all day.
  const barred = $derived(told && (entry.kind !== 'climate' || !!picture?.bars?.length || 'grants' in $live && Array.isArray($live.grants) && $live.grants.length > 0))
  const reading = $derived(touched < 0 ? undefined : picture?.points?.find(([end]) => touched < end)?.[1])
</script>

{#snippet drawing()}
  <svg viewBox="0 0 300 100" preserveAspectRatio="none" aria-hidden="true"><path class="area" d={picture?.line?.[0]} /><path d={picture?.line?.[1]} /><path class="aim" d={picture?.line?.[2]} /></svg>
{/snippet}

{#if few ? picture !== null : picture}
  {#if plain}
    <div class="plain muted" data-testid="history-{entry.key}">{#if picture?.line}{@render drawing()}{:else}{picture?.note}{/if}</div>
  {:else}
    <section class="history card muted line" data-testid="history-{entry.key}">
      <h2>{title ?? 'Last 24 hours'}</h2>
      <p class:wait={!picture} role="status">{reading ?? picture?.note ?? 'Loading…'}</p>
      {#if picture?.rows && picture.rows.length > count}<button type="button" class="chip" class:last={!few} onclick={() => { more += 48 }}>Earlier changes</button>{/if}
      {#if few || picture?.marks}
        <!-- svelte-ignore a11y_no_static_element_interactions -->
        <div class="field" data-sheet-no-drag onpointerdown={touch} onpointermove={touch}>
          {#if picture?.line || few && (!told || entry.kind === 'climate')}{@render drawing()}{/if}
          {#if barred && (few || picture?.bars?.length)}<div class="bar" class:none={picture && !picture.bars}>{#each picture?.bars as [left, width, fill, word, ink], at (at)}<span style:left="{left}%" style:width="{width}%" style:background="{fill}" style:color="{ink}">{word}</span>{/each}</div>{/if}
          {#each picture?.marks as [place, hour] (place)}<span class="mark" style:left="{place}%">{hour}</span>{/each}
          {#if reading}<span class="finger" style:left="{touched}%"></span>{/if}
        </div>
      {/if}
      {#if barred}
        <div class="log" class:few>
          {#each picture?.rows?.slice(0, count) as [fill, word, when], at (at)}
            <p class="row">{#if word[131]}<BoardFrame frame={word} />{:else}{#if fill}<span class="dot" style:background="{fill}"></span>{/if}<span class="grow">{word}</span>{/if}{when}</p>
          {/each}
        </div>
      {/if}
    </section>
  {/if}
{/if}

<style>
  /* It keeps all its rows: the page around it scrolls. */
  .history { flex-wrap: wrap; row-gap: 12px; min-height: auto; font: var(--detail); }
  h2 { font: var(--label); }
  h2, [role='status'], .grow { color: var(--ink); }
  [role='status'] { flex: 1; min-height: var(--tap); align-content: center; }
  .chip { background: var(--high); }
  .last { order: 1; }
  .field, .log, svg { width: 100%; }
  .field { position: relative; padding-bottom: 34px; touch-action: pan-y; }
  .field > * { pointer-events: none; }
  svg { display: block; height: clamp(130px, 26vh, 300px); overflow: visible; stroke: var(--primary); stroke-width: 2.5px; }
  path { vector-effect: non-scaling-stroke; }
  .area { fill: var(--primary); stroke: none; opacity: 0.16; }
  .aim { stroke: var(--muted); stroke-dasharray: 2 7; }
  .bar { position: relative; height: 48px; margin-top: 10px; overflow: hidden; border-radius: var(--inner); background: var(--high); }
  .none { visibility: hidden; }
  .bar > *, .mark, .finger { position: absolute; bottom: 0; white-space: nowrap; }
  /* A moment of motion stays visible: a day is wider than any screen. */
  .bar > * { top: 0; min-width: 2px; overflow: hidden; align-content: center; text-indent: 8px; }
  .mark { translate: -50%; }
  .finger { top: 0; bottom: 28px; width: 2px; background: var(--ink); }
  .log { display: grid; grid-template-columns: repeat(auto-fill, minmax(330px, 1fr)); gap: 0 36px; align-content: start; }
  .few { min-height: 135px; }
  .row { min-height: 44px; border-bottom: 1px solid var(--line); }
  .dot { width: 14px; height: 14px; border-radius: 50%; }
  .log :global(.vb) { flex: 1; max-width: 210px; margin-block: 10px; }
</style>
