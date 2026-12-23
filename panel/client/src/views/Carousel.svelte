<script lang="ts" module>
  import { pictures } from '../core/posters.ts'

  // For the cards that bring no store of their own. A few pictures stay for the way back.
  const shared = pictures(96_000, '', 8, true)
</script>

<script lang="ts" generics="T extends Slide">
  /**
   * Pictures that turn one at a time: by finger, arrow, key or the publisher.
   *
   * The picture follows the finger. The one on screen stays until the next is fetched and
   * decoded, and only a transform moves, so nothing flashes and nothing is blank. A picture
   * that cannot be had is asked for again quietly. Until then its slide keeps its layout,
   * with `icon` in the picture's place.
   *
   * The parent owns the place: `turn` asks for a step and the parent answers with a new `at`
   * (or, with `more`, with new `slides`). An unanswered drag springs back.
   *
   *   <Carousel {slides} {at} {turn} {paused} {pause} tap={open} icon="notifications" label="Notifications">
   *     {#snippet children(slide)}<span>{slide.text}</span>{/snippet}
   *   </Carousel>
   *
   * Style it from the parent through .deck, .deck-view, .deck-slide, .deck-none, .deck-bar,
   * .deck-dots and .deck-step.
   */
  import { untrack, type Snippet } from 'svelte'
  import { beside, flung, sideOf, type Slide } from '../core/carousel.ts'
  import { arrowStep } from '../core/notice-view.ts'
  import Icon from '../shell/Icon.svelte'
  import { foreground, session, themeOpen } from '../shell/runtime.ts'

  let { slides, at, label, icon, store, more, turn, paused, pause, tap, seen, children, foot }: {
    slides: readonly T[]
    /** The slide to show. It appears once its picture is ready. */
    at: number
    label: string
    /** Stands in for a picture that is missing or not here yet. */
    icon: string
    /** Where its pictures come from, by their whole path, when they have a limit of their own. */
    store?: typeof shared
    /**
     * True when other pictures exist that `slides` does not list. They slide in as they arrive,
     * and one that fails to load never replaces the picture on screen.
     */
    more?: boolean
    /** Asks for the next (1) or previous (-1) slide, named when it is listed. Omit it to lock the carousel. */
    turn?: (step: 1 | -1, to?: T) => void
    paused?: boolean
    /** Pauses or plays. Omit it for no button. */
    pause?: () => void
    /** A tap or Enter on the picture. */
    tap?: () => void
    /** Told which slide is on screen, as it starts to come in. That can be long after `at` when its picture is slow. */
    seen?: (slide: T) => void
    /** The words of one slide, which move with it. */
    children?: Snippet<[slide: T]>
    /** The start of the button bar, in place of the dots, which it is given to place or leave out. */
    foot?: Snippet<[dots: Snippet]>
  } = $props()

  const live = session.state
  const goal = $derived(slides[at])
  const turns = $derived(!!turn && (slides.length > 1 || !!more))

  // The slide on screen. It outlives its place in the list until another has replaced it.
  let shown: T | undefined = $state.raw()
  // The slide moving in, and the side it moves in from.
  let coming: T | undefined = $state.raw()
  let side = $state.raw(1)
  // How far the track has moved, in widths.
  let x = $state.raw(0)
  let motion: globalThis.Animation | undefined
  let land: (() => void) | undefined
  let asked = 0
  let drag: { id: number; x: number; y: number; width: number; at: number } | undefined
  let moved = false
  let dragging = $state.raw(false)
  let moving = $state.raw(false)
  let track: globalThis.HTMLElement | undefined = $state.raw()

  const { held, want, clear } = untrack(() => store ?? shared)
  // A slide shows its words after a second when someone asked for it, and after three when the
  // publisher turned to it, with or without its picture. News does not wait for an illustration.
  let late: string | undefined = $state.raw()
  const due = $derived(goal?.key !== shown?.key ? goal?.key : undefined)
  $effect(() => {
    const key = due
    const timer = setTimeout(() => (late = key), 3000)
    return () => clearTimeout(timer)
  })

  // The slide on screen, the one to show and its neighbours, in the newest wording.
  const mounted = $derived.by(() => {
    const found: Record<string, T> = {}
    for (const slide of [shown, goal, beside(slides, at, 1), beside(slides, at, -1)]) if (slide) found[slide.key] = slide
    return Object.values(found)
  })
  // A decoded picture. Undefined is on its way, '' is not to be had.
  const print = ({ src }: T) => src ? $held.get(src)?.src : ''
  const ready = (slide: T) => !!print(slide) || (!more && (print(slide) === '' || late === slide.key))

  function place(slide: T): number {
    if (slide.key === shown?.key) return 0
    if (slide.key === coming?.key) return side
    return moving ? 2 : sideOf(slides, shown?.key ?? '', slide.key)
  }

  function glide(to: number, done?: () => void): void {
    const from = x
    x = to
    moving = true
    const still = globalThis.matchMedia('(prefers-reduced-motion: reduce)').matches
    motion = track?.animate({ transform: [from, to].map((part) => `translateX(${part * 100}%)`) },
      { duration: still ? 0 : 280, easing: 'cubic-bezier(.2,.7,.3,1)' })
    land = () => {
      motion?.cancel()
      moving = false
      coming = land = undefined
      done?.()
    }
    if (motion) motion.onfinish = land
  }

  $effect(() => {
    if (dragging || moving) return
    if (!goal || !shown || goal.key === shown.key) {
      shown = goal
      if (goal) seen?.(goal)
      if (!more) asked = 0
      if (x) glide(0)
    } else if (ready(goal)) {
      const next = coming = goal
      seen?.(next)
      side = asked || sideOf(slides, shown.key, next.key)
      asked = 0
      glide(-side, () => {
        shown = next
        x = 0
      })
    } else if (x) glide(0)
  })

  // A step counts from the slide on screen, or from the one already asked for or moving in. The
  // publisher's own turn does not count while its picture is still on the way.
  function ask(step: 1 | -1, from = asked || coming ? at : here()): void {
    const to = beside(slides, from, step)
    asked = step
    setTimeout(() => (late = to?.key), 1000)
    turn?.(step, to)
  }

  function down(event: globalThis.PointerEvent & { currentTarget: globalThis.HTMLElement }): void {
    drag = turns && event.isPrimary && !event.button
      ? { id: event.pointerId, x: event.clientX, y: event.clientY, width: event.currentTarget.clientWidth, at: event.timeStamp } : undefined
    moved = false
  }
  // Left alone, Chromium takes the end of a quick swipe for a fling and the next tap, on any button,
  // for the finger that stops it: no click follows. It must not be passive, so it is not in the markup.
  $effect(() => track?.addEventListener('touchmove', (event) => { if (moved) event.preventDefault() }, { passive: false }))
  // A drag starts from the slide on screen, whatever the publisher has turned to since.
  const here = () => Math.max(slides.findIndex(({ key }) => key === shown?.key), 0)

  function move(event: globalThis.PointerEvent & { currentTarget: globalThis.HTMLElement }): void {
    if (drag?.id !== event.pointerId) return
    const dx = event.clientX - drag.x
    if (!moved) {
      if (Math.abs(dx) < 8 || Math.abs(dx) < Math.abs(event.clientY - drag.y)) return
      land?.()
      event.currentTarget.setPointerCapture(event.pointerId)
      moved = dragging = true
    }
    side = dx < 0 ? 1 : -1
    coming = beside(slides, here(), side)
    // With nothing ready to follow, the picture only gives a little.
    x = Math.max(-1, Math.min(1, dx / drag.width)) * (coming && ready(coming) ? 1 : 0.2)
  }

  function up(event: globalThis.PointerEvent): void {
    if (drag?.id !== event.pointerId) return
    const step = dragging && event.type === 'pointerup' && flung(event.clientX - drag.x, drag.width, event.timeStamp - drag.at)
    drag = undefined
    if (step) ask(step, here())
    dragging = false
  }

  const me = {}
  $effect(() => {
    if ($live.denied) {
      want(me, [])
      clear()
    } else if ($live.phase === 'live' && $live.viewId === 'home' && $live.requestedViewId === 'home' && !$themeOpen && $foreground) {
      want(me, mounted.flatMap(({ src }) => src ?? []))
    }
  })
  $effect(() => () => {
    want(me, [])
    motion?.cancel()
  })
</script>

{#snippet dots()}
  {#if turns}
    <span class="deck-dots" role="img" aria-label="{at + 1} of {slides.length}">
      {#if slides.length > 12}{at + 1} of {slides.length}{:else}
        {#each slides as slide, place (slide.key)}<span class:on={place === at}></span>{/each}
      {/if}
    </span>
  {/if}
{/snippet}

{#snippet step(label: string, name: string, act: () => void)}
  <button type="button" class="deck-step" aria-label={label} onclick={act}><Icon {name} /></button>
{/snippet}

<div class="deck" role="group" aria-roledescription="carousel" aria-label={label}>
  <button type="button" class="deck-view" data-testid="carousel-view" data-key={shown?.key}
    onpointerdown={down} onpointermove={move} onpointerup={up} onpointercancel={up}
    onclick={(event) => { if (!event.detail || !moved) tap?.() }}
    onkeydown={(event) => {
      const step = turns && arrowStep(event)
      if (!step) return
      event.preventDefault()
      ask(step)
    }}>
    <span class="deck-track" bind:this={track} style:transform="translateX({x * 100}%)">
      {#each mounted as slide (slide.key)}
        {@const url = print(slide)}
        <span class="deck-slide" style:translate="{place(slide) * 100}%" aria-hidden={slide.key !== shown?.key}>
          <span class="deck-none"><Icon name={icon} /></span>
          {#if url}
            <img src={url} alt="" decoding="sync" draggable="false" />
          {/if}
          {@render children?.(slide)}
        </span>
      {/each}
    </span>
  </button>
  {#if turns || pause || foot}
    <div class="deck-bar">
      {#if foot}{@render foot(dots)}{:else}{@render dots()}{/if}
      {#if turns}{@render step('Previous', 'back', () => ask(-1))}{/if}
      {#if pause}{@render step(paused ? 'Play' : 'Pause', paused ? 'play' : 'pause', pause)}{/if}
      {#if turns}{@render step('Next', 'next', () => ask(1))}{/if}
    </div>
  {/if}
</div>

<style>
  .deck { display: grid; grid-template: minmax(0, 1fr) auto / minmax(0, 1fr); height: 100%; min-height: 0; }
  .deck-view { position: relative; min-width: 0; min-height: 0; overflow: hidden; touch-action: pan-y; }
  /* The picture answers a touch by following it. */
  .deck-view:active:enabled { transform: none; }
  /* A pixel wider on each side than the window, so no edge of a neighbor shows when a width is not whole. */
  .deck-track { position: absolute; inset: 0 -1px; will-change: transform; }
  .deck-slide { position: absolute; inset: 0; padding: 0 1px; display: grid; grid-template: minmax(0, 1fr) auto / minmax(0, 1fr); }
  .deck-slide > :global(*) { grid-area: 2 / 1; }
  .deck-none, .deck-slide > img { position: relative; grid-area: 1 / 1; width: 100%; height: 100%; min-height: 0; object-fit: cover; }
  .deck-none { display: grid; place-items: center; color: var(--muted); background: linear-gradient(140deg, var(--high), var(--surface)); }
  .deck-none > :global(svg) { width: 56px; height: 56px; opacity: .4; }
  .deck-bar { display: flex; align-items: center; }
  .deck-dots { display: flex; flex: 1; flex-wrap: wrap; gap: 6px; }
  .deck-dots > span { width: 8px; height: 8px; border-radius: 50%; background: var(--muted); opacity: .5; }
  .deck-dots > .on { background: var(--primary); opacity: 1; }
  .deck-step { display: grid; place-items: center; min-width: 48px; min-height: 48px; border-radius: 50%; }
  .deck-step:active { background: var(--high); }
</style>
