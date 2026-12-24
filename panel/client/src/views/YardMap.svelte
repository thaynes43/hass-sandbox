<script module lang="ts">
  /** Each picture's shape, corrected once seen, so the map opens at its final size. */
  const shapes: Record<string, number> = { day: 16 / 9, dusk: 1.5 }

  // The gateway pins positions 1 to 19 to exact lights (`_FRONT_YARD_POSITIONS`).
  const SHORTCUTS = ['', 'All lilies', 'All callas', 'Porch', 'Front door']
  const ICONS = {
    lily: 'M12 2l3 3.4L19 3v7a7 7 0 0 1-6 6.9V22h-2v-5.1A7 7 0 0 1 5 10V3l4 2.4Z',
    calla: 'M7.7 3a4.7 4.7 0 0 1 4.3 2.8 4.7 4.7 0 1 1 6.2 6.2 4.7 4.7 0 1 1-6.2 6.2 4.7 4.7 0 1 1-6.2-6.2A4.7 4.7 0 0 1 7.7 3ZM12 9.4a2.6 2.6 0 1 0 0 5.2 2.6 2.6 0 0 0 0-5.2Z',
    porch: 'M12 6.5c5.8 0 10 2.4 10 5.5s-4.2 5.5-10 5.5S2 15.1 2 12s4.2-5.5 10-5.5Zm0 2c-4.7 0-8 1.7-8 3.5 0 .8.6 1.5 1.7 2.1C7 12.7 9.3 12 12 12s5 .7 6.3 2.1C19.4 13.5 20 12.8 20 12c0-1.8-3.3-3.5-8-3.5Z',
    door: 'M12 2a2 2 0 0 1 2 2v2l4 3H6l4-3V4a2 2 0 0 1 2-2ZM7.5 10.5h9L15 19H9ZM10 20.5h4V22h-4Z',
    post: 'M12 1l5.5 3.6V6h-11V4.6ZM7.5 7.3h9L14.8 13.5H9.2ZM11 15h2v5.5h2.5V22h-7v-1.5H11Z',
  }
  const kindOf = (yard = 0): keyof typeof ICONS =>
    yard === 1 || yard > 13 ? 'lily' : yard === 3 ? 'porch' : yard === 4 ? 'door' : yard === 5 ? 'post' : 'calla'
</script>

<script lang="ts">
  import type { DeviceControls } from '../core/device-controls.ts'
  import { ending } from '../core/opening.ts'
  import type { Entry } from '../core/view-model.ts'
  import { detail } from '../shell/runtime.ts'
  import { tileLevel } from './device-level.ts'
  import { devicePress } from './device-press.ts'
  import { REPEAT_MS, tileHold } from './room-gestures.ts'
  import Photo from './Photo.svelte'

  let { entries, controls, revision }: { entries: readonly Entry[]; controls?: DeviceControls; revision: string } = $props()

  const { press, move, cancel, keyPress, invoke } = devicePress()
  const hold = tileHold()
  $effect(() => hold.stop)

  let shape = $derived(shapes[revision])
  let list = $state(false)
  // The markers keep their places while the picture loads. If none has arrived
  // by then the list stands in. A picture lost later leaves the map usable.
  let late = $state(false)
  let wait: ReturnType<typeof setTimeout>
  $effect(() => {
    wait = setTimeout(() => { late = true }, 2500)
    return () => clearTimeout(wait)
  })
  function measure(event: globalThis.Event) {
    const { naturalWidth, naturalHeight } = event.target as globalThis.HTMLImageElement
    clearTimeout(wait)
    late = false
    if (naturalHeight) shape = shapes[revision] = naturalWidth / naturalHeight
  }

  // The markers have no captions, so one line reports a pending or refused change.
  const report = $derived.by(() => {
    if (import.meta.env.VITE_PANEL_CONTROLS !== '1') return ''
    for (const entry of entries) {
      const power = controls?.power(entry)
      if (power?.pending || power?.note) return `${entry.label} · ${power.pending ? 'Updating…' : power.note}`
    }
    return ''
  })
  const open = (entry: Entry) => detail.set({ title: entry.label, key: entry.key })
  const fold = () => {
    ending() // the map changes its size, and a light comes under the finger
    list = !list
  }
  let sent = ''
  let at = 0
  /** Tap toggles as on the original map. Without that grant it opens details. */
  function tap(entry: Entry): (() => void) | undefined {
    const power = import.meta.env.VITE_PANEL_CONTROLS === '1' ? controls?.power(entry) : undefined
    return power?.enabled ? () => {
      // A double tap on one light cannot undo itself, as on the room tiles.
      const now = performance.now()
      if (sent === entry.key && now - at < REPEAT_MS) return
      sent = entry.key
      at = now
      power.invoke()
    } : power?.pending ? undefined : () => open(entry)
  }
</script>

<div class="yard" class:late class:list style:--shape={shape} onloadcapture={measure}>
  <Photo yard {revision} />
  {#each entries as entry (entry.key)}
    {@const power = import.meta.env.VITE_PANEL_CONTROLS === '1' ? controls?.power(entry) : undefined}
    {@const kind = kindOf(entry.yard)}
    {@const caption = SHORTCUTS[entry.yard ?? 0]}
    <button
      type="button"
      class:shortcut={caption}
      data-yard={entry.yard}
      data-kind={kind}
      data-state={entry.state === 'on' || entry.state === 'off' ? entry.state : 'unknown'}
      style:--level="{tileLevel(entry) ?? 100}%"
      aria-label={entry.label + ', ' + (entry.state || 'unavailable')}
      aria-pressed={power?.enabled ? entry.state === 'on' : undefined}
      aria-busy={power?.pending}
      onpointerdown={event => {
        const { currentTarget } = event
        press(event, tap(entry))
        hold.down(event, () => open(entry), () => cancel({ currentTarget } as unknown as globalThis.Event))
      }}
      onpointermove={event => { move(event); hold.move(event) }}
      onpointerup={hold.stop}
      onpointercancel={event => { cancel(event); hold.stop() }}
      onblur={event => { cancel(event); hold.stop() }}
      onkeydown={event => keyPress(event, tap(entry))}
      oncontextmenu={event => hold.menu(event, () => open(entry))}
      onclick={event => invoke(event, tap(entry))}
    >
      <span class="mark"><svg viewBox="0 0 24 24" aria-hidden="true"><path d={ICONS[kind]} /></svg></span>{caption}
    </button>
  {/each}
  <button type="button" class="chip yard-list" aria-expanded={list} onclick={fold}>{list ? 'Hide list' : 'List'}</button>
  {#if report}<p class="yard-note" role="status">{report}</p>{/if}
</div>
