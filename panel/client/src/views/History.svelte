<script lang="ts">
  import type { Entry } from '../core/view-model.ts'
  import { foreground, session } from '../shell/runtime.ts'
  import BoardFrame from './BoardFrame.svelte'

  // What one device did in the last 24 hours. The gateway sends it drawn and worded, so this only shows it.
  // It has none of a door or a lock for a display that only looks, and then nothing shows here.
  // `plain` is the line of the last three, for a tile that says the rest. `title` heads one of several.
  // `few` is for a sheet that stands in the middle: it has its height before the answer, so nothing moves.
  let { entry, few, plain, title }: { entry: Entry; few?: boolean; plain?: boolean; title?: string } = $props()

  interface Picture {
    note: string; line?: string[]; bars?: [left: number, width: number, look: string, word: string][]
    marks?: [place: number, hour: string][]; points?: [end: number, text: string][]; rows?: [look: string, word: string, when: string][]
  }
  const live = session.state
  const epoch = $derived($live.phase === 'live' && $live.requestedViewId === $live.viewId && $live.epoch)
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
  const reading = $derived(touched < 0 ? undefined : picture?.points?.find(([end]) => touched < end)?.[1])
</script>

{#if few ? picture !== null : picture}
  <section class="history {plain ? 'plain' : few ? 'card few' : 'card'}" data-testid="history-{entry.key}">
    <h2>{title ?? 'Last 24 hours'}</h2>
    <p role="status">{reading ?? picture?.note ?? 'Loading…'}</p>
    {#if picture?.rows && picture.rows.length > count}<button type="button" class="chip" onclick={() => { more += 48 }}>Earlier changes</button>{/if}
    <!-- svelte-ignore a11y_no_static_element_interactions -->
    <div class="field" data-sheet-no-drag onpointerdown={touch} onpointermove={touch}>
      {#if picture?.line || few && (!told || entry.kind === 'climate')}
        <svg viewBox="0 0 300 100" preserveAspectRatio="none" aria-hidden="true"><path class="area" d={picture?.line?.[0]} /><path d={picture?.line?.[1]} /><path class="aim" d={picture?.line?.[2]} /></svg>
      {/if}
      {#if told}<div class="bar">{#each picture?.bars as [left, width, look, word], at (at)}<span class="{look}" style:left="{left}%" style:width="{width}%">{word}</span>{/each}</div>{/if}
      {#each picture?.marks as [place, hour] (place)}<span class="mark" style:left="{place}%">{hour}</span>{/each}
      {#if reading}<span class="finger" style:left="{touched}%"></span>{/if}
    </div>
    {#if told}
      <div class="log">
        {#each picture?.rows?.slice(0, count) as [look, word, when], at (at)}
          <p class="{look}">{#if word[131]}<BoardFrame frame={word} />{:else}<span class="grow">{word}</span>{/if}{when}</p>
        {/each}
      </div>
    {/if}
  </section>
{/if}

<style>
  /* It keeps all its rows: the page around it scrolls. */
  .history { display: flex; flex-wrap: wrap; min-height: auto; align-items: center; gap: 12px 24px; color: var(--muted); font: var(--detail); }
  h2 { font: var(--label); }
  h2, [role='status'], .log span { color: var(--ink); }
  [role='status'] { flex: 1; min-height: var(--tap); align-content: center; }
  .field { position: relative; width: 100%; padding-bottom: 34px; touch-action: pan-y; }
  .field > * { pointer-events: none; }
  svg { display: block; width: 100%; height: clamp(130px, 26vh, 300px); overflow: visible; }
  path { fill: none; stroke: var(--primary); stroke-width: 2.5px; stroke-linecap: round; stroke-linejoin: round; vector-effect: non-scaling-stroke; }
  .area { fill: color-mix(in srgb, var(--primary) 16%, transparent); stroke: none; }
  .aim { stroke: var(--muted); stroke-dasharray: 2 7; }
  .bar { position: relative; height: 48px; margin-top: 10px; overflow: hidden; border-radius: var(--inner); background: var(--high); }
  .bar:empty { display: none; }
  .bar > *, .log p::before { background: color-mix(in oklab, var(--tone, var(--primary)) var(--part, 100%), var(--surface)); }
  /* A moment of motion stays visible: a day is wider than any screen. */
  .bar span { position: absolute; inset-block: 0; min-width: 2px; overflow: hidden; align-content: center; text-indent: 8px; white-space: nowrap; color: var(--on, var(--ink)); }
  .s0, .s2, .warm, .cool { --on: var(--surface); }
  .s1 { --part: 40%; }
  .s2 { --part: 72%; }
  .s3 { --part: 24%; }
  .warm { --tone: var(--warm); }
  .cool { --tone: var(--cool); }
  .idle { --tone: var(--high); }
  .na { --tone: var(--muted); --part: 34%; }
  .mark { position: absolute; bottom: 0; translate: -50%; }
  .finger { position: absolute; inset: 0 auto 28px; width: 2px; background: var(--ink); }
  .log { display: grid; grid-template-columns: repeat(auto-fill, minmax(330px, 1fr)); gap: 0 36px; width: 100%; }
  .log p { display: flex; align-items: center; gap: 12px; min-height: 44px; border-bottom: 1px solid var(--line); white-space: nowrap; }
  .log .grow { white-space: normal; }
  .log :global(.vb) { flex: 1; max-width: 210px; margin-block: 10px; }
  /* Beside the words there is room for it in a sheet of its own width only. */
  .history:not(.few) button { order: 1; }
  .few .bar { display: block; }
  .few .log { min-height: 135px; align-content: start; }
  .log p::before { width: 14px; height: 14px; border-radius: 50%; content: ''; }
  .log .none::before { display: none; }
  /* The lower row of a tile, which takes the touch. */
  .plain { min-height: 0; align-self: end; gap: 0; height: calc(var(--snap-step) - 4px); margin-bottom: 4px; overflow: hidden; border-radius: 0 0 17px 17px; pointer-events: none; }
  .plain h2 { display: none; }
  .plain p { min-height: 0; padding: 0 16px; }
  .plain :is(.field, svg) { height: 100%; padding: 0; }
</style>
