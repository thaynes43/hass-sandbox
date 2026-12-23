<script lang="ts">
  import type { Entry } from '../core/view-model.ts'
  import { amount, graphed, loadHistory, trace, type History, type Hours } from '../core/room-history.ts'
  import { foreground, session } from '../shell/runtime.ts'

  // Recent readings of one room sensor. It reads when it is shown and then every five minutes.
  // `plain` draws the line only, for a tile that says the rest.
  let { entry, hours, plain }: { entry: Entry; hours: Hours; plain?: boolean } = $props()

  const live = session.state
  const epoch = $derived($live.phase === 'live' && $live.available && !$live.stale && !$live.denied && $live.requestedViewId === $live.viewId ? $live.epoch : null)
  const key = $derived(entry.key)
  let history = $state.raw<History | null>()
  const end = (from: History) => (from.start + from.step * from.values.length) * 1000

  $effect(() => {
    const [asked, period, at] = [key, hours, epoch]
    if (!$foreground || at === null) return
    const stop = new globalThis.AbortController()
    let timer: ReturnType<typeof setTimeout>
    async function load() {
      const found = await loadHistory(asked, period, Number(at), stop.signal)
      if (stop.signal.aborted) return
      // A failed read keeps the last line for a while, and never passes an old one off as recent.
      if (found || !history || Date.now() - end(history) > 1_200_000) history = found
      timer = found ? setTimeout(load, 300_000) : setTimeout(load, 60_000)
    }
    void load()
    return () => { stop.abort(); clearTimeout(timer) }
  })

  const drawn = $derived(history && trace(history, graphed(entry)))
  let touched = $state.raw<number | null>(null)
  const point = $derived(history && touched !== null ? history.values[touched] ?? null : null)
  const clock = (index: number) => history ? new Date((history.start + history.step * (index + .5)) * 1000).toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit' }) : ''
  function touch(event: globalThis.PointerEvent & { currentTarget: globalThis.Element }) {
    if (!history || plain) return
    const box = event.currentTarget.getBoundingClientRect()
    touched = Math.max(0, Math.min(history.values.length - 1, Math.round((event.clientX - box.left) / box.width * (history.values.length - 1))))
  }
  const leave = () => { touched = null }
</script>

<figure class:plain data-testid="history-{entry.key}">
  {#if drawn && history}
    <!-- svelte-ignore a11y_no_static_element_interactions -->
    <div class="plot" onpointerdown={touch} onpointermove={event => { if (event.pressure || event.pointerType === 'mouse') touch(event) }} onpointerup={leave} onpointercancel={leave} onpointerleave={leave}>
      <svg viewBox="0 0 300 100" preserveAspectRatio="none" role="img"
        aria-label={`${entry.label}, last ${hours} hours: low ${amount(drawn.low, entry)}, high ${amount(drawn.high, entry)}`}>
        <path class="area" d={drawn.area} /><path class="line" d={drawn.line} />
      </svg>
      {#if point !== null && touched !== null}<i style:left={`${touched / (history.values.length - 1) * 100}%`}></i>{/if}
    </div>
    {#if !plain}
      <figcaption>
        {#if touched !== null}<b>{clock(touched)}</b><b>{point === null ? 'No reading' : amount(point, entry)}</b>
        {:else}<span>{hours} hours ago</span><span>Low {amount(drawn.low, entry)} · High {amount(drawn.high, entry)}</span><span>Now</span>{/if}
      </figcaption>
    {/if}
  {:else if history === null}
    <figcaption class="none">No readings for the last {hours} hours</figcaption>
  {/if}
</figure>

<style>
  figure { display: flex; flex-direction: column; gap: 8px; min-width: 0; min-height: 0; margin: 0; }
  .plot { position: relative; height: 170px; touch-action: pan-y; }
  .plain, .plain > .plot { flex: 1; height: auto; min-height: 0; }
  svg { position: absolute; inset: 0; width: 100%; height: 100%; overflow: visible; }
  path { fill: none; }
  .line { stroke: var(--primary); stroke-width: 2.5px; stroke-linecap: round; stroke-linejoin: round; vector-effect: non-scaling-stroke; }
  .area { stroke: none; fill: color-mix(in srgb, var(--primary) 16%, transparent); }
  i { position: absolute; inset: 0 auto 0 0; width: 2px; margin-left: -1px; background: var(--muted); pointer-events: none; }
  figcaption { display: flex; justify-content: space-between; gap: 12px; min-height: 24px; color: var(--muted); font: 400 17px/24px var(--font); }
  figcaption b { color: var(--ink); font-weight: 500; }
  .none { margin: auto 0; }
  @media (max-height: 780px) { .plot { height: 130px; } figcaption { font-size: 16px; } }
</style>
