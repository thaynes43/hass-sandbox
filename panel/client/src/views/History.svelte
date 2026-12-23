<script lang="ts">
  import { untrack } from 'svelte'
  import { formatClock, type Entry } from '../core/view-model.ts'
  import { ago, amount, DAY, drawable, graphed, hourMarks, lasted, loadHistory, looks, measured, stretches, summary, trace,
    type History, type Hours, type Stretch } from '../core/room-history.ts'
  import { foreground, now, session } from '../shell/runtime.ts'

  // What one device did lately: a line for a number, a bar and a list of changes for a state, and when it last
  // changed. It reads when it is shown and then every five minutes. `plain` draws the line only, for a tile
  // that says the rest. `title` heads one of several.
  let { entry, hours, plain, title }: { entry: Entry; hours: Hours; plain?: boolean; title?: string } = $props()

  const live = session.state
  const epoch = $derived($live.phase === 'live' && $live.available && !$live.stale && !$live.denied && $live.requestedViewId === $live.viewId ? $live.epoch : null)
  const key = $derived(entry.key)
  let history = $state.raw<History | null>()
  let shown = ''

  $effect(() => {
    const [asked, period, at] = [key, hours, epoch]
    if (!$foreground || at === null) return
    if (shown !== asked) history = undefined
    shown = asked
    const stop = new globalThis.AbortController()
    let timer: ReturnType<typeof setTimeout>
    async function load() {
      const found = await loadHistory(asked, period, Number(at), stop.signal)
      if (stop.signal.aborted) return
      // A failed read keeps the last answer for a while, and never passes an old one off as recent.
      if (found || !history || Date.now() / 1000 - history.start > period * 3600 + 1200) history = found
      timer = found ? setTimeout(load, 300_000) : setTimeout(load, 60_000)
    }
    void load()
    return () => { stop.abort(); clearTimeout(timer) }
  })

  // The panel hears of a change at once, so the picture need not wait for the next read.
  const word = $derived(entry.kind === 'climate' && typeof entry.attributes.hvac_action === 'string' ? entry.attributes.hvac_action : entry.state)
  let heard: { key: string; state: string | null; word: string | null } | undefined
  $effect(() => {
    const next = { key, state: entry.state, word }
    untrack(() => {
      const last = heard
      heard = next
      if (!history || last?.key !== next.key) return
      const at = Date.now() / 1000
      if (last.state !== next.state) history = { ...history, changed: at }
      if (last.word !== next.word && history.runs.length) history = { ...history, runs: [...history.runs, [at - history.start, next.word]] }
    })
  })

  // A minute is less than a pixel here, so the picture is drawn once a minute and not once a second.
  const minute = $derived(Math.ceil($now / 60_000) * 60)
  const span = $derived(!history ? DAY : history.runs.length ? Math.max(DAY, minute - history.start) : history.step * history.values.length)
  const drawn = $derived(history && drawable(history) ? trace(history, graphed(entry)) : null)
  const parts = $derived(history && !plain ? stretches(history.runs, span) : [])
  const words = $derived(looks(entry, parts, minute * 1000))
  // Rests first: the edge of a short change lies over them and stays visible.
  const bars = $derived([...words].sort(([, a], [, b]) => Number(b.rest) - Number(a.rest)).map(([word, { look }]) => ({
    look, d: parts.filter(part => part.word === word).map(({ from, until }) => `M${from} 0H${until}V1H${from}Z`).join(''),
  })))
  const marks = $derived(history && !plain ? hourMarks(history.start * 1000, (history.start + span) * 1000) : [])

  const FIRST = 12
  let whole = $state.raw(false)
  const log = $derived(parts.filter(({ from }) => from > 0).reverse())

  let touched = $state.raw<number | null>(null)
  let rest: ReturnType<typeof setTimeout>
  const leave = () => { clearTimeout(rest); touched = null }
  function touch(event: globalThis.PointerEvent & { currentTarget: globalThis.Element }) {
    if (plain || !history) return
    clearTimeout(rest)
    const box = event.currentTarget.getBoundingClientRect()
    touched = Math.max(0, Math.min(.9999, (event.clientX - box.left) / box.width)) * span
  }
  // A quick tap leaves time to read what it found.
  const lift = () => { rest = setTimeout(leave, 5000) }
  $effect(() => leave)

  const clock = (seconds: number) => formatClock(((history?.start ?? 0) + seconds) * 1000, minute * 1000)
  const told = ({ from, until, word }: Stretch) => `${words.get(word)?.value} · ${from > 0 ? clock(from) : 'before'} – ${until < span ? clock(until) : 'now'} · ${from > 0 ? '' : 'over '}${lasted(until - from)}`
  const found = $derived.by(() => {
    if (touched === null || !history) return ''
    const at = touched
    const value = drawn && history.values[Math.min(history.values.length - 1, Math.floor(at / history.step))]
    const part = parts.find(({ until }) => at < until)
    return [drawn && clock(at), drawn && (value === null ? 'No reading' : amount(Number(value), entry)), part && (drawn ? words.get(part.word)?.value : told(part))].filter(Boolean).join(' · ')
  })
</script>

{#snippet line()}
  {#if drawn}
    <!-- A day old answer ends before the bar below it does. -->
    <svg viewBox="0 0 {parts.length ? 300 * span / DAY : 300} 100" preserveAspectRatio="none" role="img"
      aria-label={`${entry.label}, last ${hours} hours: low ${amount(drawn.low, entry)}, high ${amount(drawn.high, entry)}`}>
      <path class="area" d={drawn.area} /><path class="line" d={drawn.line} />{#if drawn.target}<path class="line aim" d={drawn.target} />{/if}
    </svg>
  {/if}
{/snippet}

{#if plain}
  <div class="plain" data-testid="history-{key}">
    {#if drawn}<div class="plot">{@render line()}</div>{:else if history !== undefined}<p>No readings for the last {hours} hours</p>{/if}
  </div>
{:else}
  <section class="history" aria-label="History" data-testid="history-{key}">
    <div class="top">
      <h2>{title ?? 'Last 24 hours'}</h2>
      <p class:found role="status">{found || (history === null ? 'The history did not load. The panel tries again in a minute.' : drawn ? `Low ${amount(drawn.low, entry)} · High ${amount(drawn.high, entry)}` : history?.values.length ? 'No readings' : summary(parts, words))}</p>
      {#if history?.changed}<p data-testid="history-changed">Changed {ago(history.changed * 1000, $now)}</p>{/if}
    </div>
    {#if history !== null}
      <!-- svelte-ignore a11y_no_static_element_interactions -->
      <div class="field" data-sheet-no-drag aria-busy={!history} onpointerdown={touch} onpointerup={lift} onpointercancel={lift} onpointerleave={event => { if (event.pointerType === 'mouse') leave() }}
        onpointermove={event => { if (event.pressure || event.pointerType === 'mouse') touch(event) }}>
        {#if drawn || (!history && (measured(entry) || /^(climate|weather)$/.test(entry.kind)))}<div class="plot">{@render line()}</div>{/if}
        {#if parts.length || (!history && !measured(entry))}
          <div class="bar" class:thin={drawn}>
            <svg viewBox="0 0 {span} 1" preserveAspectRatio="none" aria-hidden="true">{#each bars as { look, d } (look + d)}<path class="{look}" {d} />{/each}</svg>
            {#each parts as { from, until, word } (from)}
              {#if until - from > span * .12}
                <span class="{words.get(word)?.look}" style:left="{from / span * 100}%" style:width="{(until - from) / span * 100}%">{words.get(word)?.value}</span>
              {/if}
            {/each}
          </div>
        {/if}
        <div class="marks" aria-hidden="true">{#each marks as { place, text } (place)}<span style:left="{place}%">{text}</span>{/each}</div>
        {#if touched !== null}<span class="finger" style:left="{touched / span * 100}%"></span>{/if}
      </div>
    {/if}
    {#if log.length}
      <div class="log" role="list" aria-label="Changes">
        {#each whole ? log : log.slice(0, FIRST) as part (part.from)}
          <p role="listitem"><span class="dot {words.get(part.word)?.look}"></span><span class="ell">{words.get(part.word)?.value}</span><span>{clock(part.from)}</span><span>{part.until < span ? lasted(part.until - part.from) : 'now'}</span></p>
        {/each}
      </div>
      {#if !whole && log.length > FIRST}<button type="button" class="chip" onclick={() => { whole = true }}>Show all {log.length} changes</button>{/if}
    {/if}
  </section>
{/if}

<style>
  .plain { display: flex; flex-direction: column; min-width: 0; min-height: 0; }
  .plain > p { margin: auto 0; padding: 0 16px 14px; color: var(--muted); font: 400 17px/24px var(--font); }
  .plot { position: relative; height: clamp(130px, 26vh, 300px); }
  .plain > .plot { flex: 1; height: auto; min-height: 0; }
  svg { position: absolute; inset: 0 auto 0 0; width: 100%; height: 100%; }
  .plot svg { overflow: visible; }
  .line { fill: none; stroke: var(--primary); stroke-width: 2.5px; stroke-linecap: round; stroke-linejoin: round; vector-effect: non-scaling-stroke; }
  .area { fill: color-mix(in srgb, var(--primary) 16%, transparent); }
  .aim { stroke: var(--muted); stroke-width: 2px; stroke-dasharray: 2 7; }
  .history { display: flex; flex-direction: column; gap: 12px; min-width: 0; padding: 18px 22px; border-radius: var(--radius); background: var(--surface); color: var(--muted); font: 400 18px/24px var(--font); }
  .top { display: flex; flex-wrap: wrap; align-items: baseline; gap: 4px 24px; }
  h2 { color: var(--ink); font: 500 20px/26px var(--font); }
  .top > [role='status'] { flex: 1; min-width: 0; font-variant-numeric: tabular-nums; }
  .found { color: var(--ink); font-weight: 500; }
  .field { position: relative; display: grid; gap: 10px; touch-action: pan-y; }
  .bar { position: relative; height: 64px; overflow: hidden; border-radius: var(--inner); background: var(--high); }
  .thin { height: 36px; }
  .bar span { position: absolute; inset-block: 0; display: block; align-content: center; padding: 0 8px; overflow: hidden; font-weight: 500; text-overflow: ellipsis; white-space: nowrap; pointer-events: none; }
  /* The stroke keeps a moment of motion visible: a day is wider than any screen. */
  .bar path { stroke-width: 1.5px; vector-effect: non-scaling-stroke; }
  .s0, .s2 { --on: var(--surface); }
  .s0 { --look: var(--primary); }
  .s1 { --look: color-mix(in oklab, var(--primary) 40%, var(--surface)); }
  .s2 { --look: color-mix(in oklab, var(--primary) 72%, var(--surface)); }
  .s3 { --look: color-mix(in oklab, var(--primary) 24%, var(--surface)); }
  .s4 { --look: color-mix(in oklab, var(--ink) 38%, var(--surface)); }
  .warm { --look: var(--warm); --on: var(--surface); }
  .cool { --look: var(--cool); --on: var(--surface); }
  .idle { --look: var(--high); --on: var(--muted); }
  .na { --look: color-mix(in oklab, var(--muted) 34%, var(--surface)); }
  .bar path { fill: var(--look); stroke: var(--look); }
  .bar path:is(.idle, .na) { stroke: none; }
  .bar span { color: var(--on, var(--ink)); }
  .marks { position: relative; height: 24px; font-size: 16px; }
  .marks span { position: absolute; transform: translateX(-50%); white-space: nowrap; }
  .marks span::before { position: absolute; bottom: 100%; left: 50%; width: 1px; height: 10px; background: var(--line); content: ''; }
  .finger { position: absolute; inset: 0 auto 24px 0; width: 2px; margin-left: -1px; background: var(--ink); pointer-events: none; }
  .log { display: grid; grid-template-columns: repeat(auto-fill, minmax(330px, 1fr)); gap: 0 36px; }
  .log > p { display: flex; align-items: center; gap: 12px; min-height: 44px; border-bottom: 1px solid color-mix(in srgb, var(--line) 50%, transparent); font-variant-numeric: tabular-nums; }
  .log .ell { flex: 1; color: var(--ink); }
  .log > p > :last-child { min-width: 92px; text-align: right; }
  .dot { flex: none; width: 14px; height: 14px; border-radius: 50%; background: var(--look); }
  .chip { align-self: center; }
</style>
