<script lang="ts">
  import { cardEpoch, timerTileEpoch } from '../core/card-actions.ts'
  import { photoPlace, photoReel, photoStep, playPhoto, type Playback } from '../core/photo-reel.ts'
  import type { Entry } from '../core/view-model.ts'
  import Icon from '../shell/Icon.svelte'
  import { detail, session } from '../shell/runtime.ts'
  import Carousel from './Carousel.svelte'

  // The photo frame: the picture, and the frame's own previous, pause and next. On Home it is the
  // card, with the filter's name and its settings. In the settings sheet it is the picture alone.
  let { entry, count, open }: { entry: Entry; count?: number; open?: () => void } = $props()

  const live = session.state
  const acts = $derived(import.meta.env.VITE_PANEL_CONTROLS === '1' && 'grants' in $live && Array.isArray($live.grants) && $live.grants.length > 0)

  // The gateway draws the picture at exactly this size, so nothing here scales or filters it.
  let box: globalThis.HTMLElement | undefined = $state.raw()
  let size = $state.raw('')
  $effect(() => {
    const view = box?.querySelector('.deck-view')
    if (!view) return
    const observer = new globalThis.ResizeObserver(() => {
      const scale = globalThis.devicePixelRatio
      const [width, height] = [view.clientWidth, view.clientHeight].map((side) => Math.round(side * scale))
      size = width > 9 && height > 9 ? `${width}x${height}` : ''
    })
    observer.observe(view)
    return () => observer.disconnect()
  })

  // The neighbors load after the photo itself has had the line.
  let near = $state.raw(false)
  $effect(() => {
    const timer = setTimeout(() => { near = true }, 2500)
    return () => clearTimeout(timer)
  })

  // The photo a hand turned to. It stays until the frame reports it, or fails to.
  let held: string | undefined = $state.raw()
  let wish: boolean | undefined = $state.raw()
  let failed = $state.raw(false)
  // Under an open sheet the card rests. It catches up when the sheet closes.
  let rested: Entry | undefined = $state.raw()
  $effect.pre(() => {
    if (!open || !$detail || !rested) rested = entry
  })
  const shown = $derived(rested ?? entry)
  const reel = $derived(photoReel(shown, size, held, acts && near))
  const alone = $derived(shown.photoRail?.of === 1)
  const paused = $derived(wish ?? entry.state === 'paused')

  let queued: Playback | undefined
  let busy = false
  async function send(next: Playback): Promise<void> {
    queued = next
    failed = false
    if (busy) return
    busy = true
    // Only the latest wish matters. A quick second swipe replaces one still waiting.
    while (queued) {
      const body: Playback = queued
      queued = undefined
      const done = await playPhoto(body, () => cardEpoch() ?? timerTileEpoch())
      if (queued) continue
      failed = !done
      // The answer can come just before the published state.
      if (done) await new Promise((resolve) => setTimeout(resolve, 1000))
      if (!queued) held = wish = undefined
    }
    busy = false
  }

  function turn(step: 1 | -1): void {
    near = true
    if (!shown.photoRail) {
      wish = true
      return void send({ op: step > 0 ? 'next' : 'previous' })
    }
    const photo = photoStep(photoReel(shown, size, held), step)
    if (!photo) return
    held = photo
    wish = true
    void send({ op: 'show', photo })
  }

  function pause(): void {
    wish = !paused
    // Turning to a photo already pauses the frame.
    if (!held || !wish) void send({ op: 'pause', paused: wish })
  }
</script>

<div class:card={open} class:group={open} class="reel" bind:this={box} data-testid={open && 'group-photos'}
  data-slot={open && 'home.photos'} data-count={count}>
  <Carousel slides={size ? reel.slides : []} at={size ? reel.at : 0} label="Photos" icon="photos" more
    turn={acts && !alone ? turn : undefined} {paused} pause={acts ? pause : undefined} tap={open}>
    {#snippet foot()}
      {#if open}
        <button type="button" class="set" title="Photo settings" onclick={open}>
          <Icon name="cog" set="subject" />
          <span class="about" data-testid="entry-{entry.key}">
            <span class="kicker" role="status">
              {#if failed}No answer. Try again.{:else}<span>Immich filter</span> {photoPlace(shown, held, paused)}{/if}
            </span>
            <span class="name">{entry.photoFilter ?? 'Photo frame'}</span>
          </span>
        </button>
      {:else if failed}<p role="status">No answer from the frame. Try again.</p>{/if}
    {/snippet}
  </Carousel>
</div>

<style>
  .reel { container-type: size; min-width: 0; min-height: 0; flex: 1; }
  /* Whole pixels, or a hairline of the next photo shows at the edge. The picture is 3:4, as most
     photos are, where the place is tall enough for the name and the buttons under it. */
  .reel :global(.deck) { width: round(down, 100%, 1px); height: round(down, 100%, 1px); }
  .reel :global(.deck-view) { border-radius: var(--inner); }
  .reel :global(.deck-bar) { min-height: 48px; }
  .reel :global(.deck-bar svg) { flex: none; width: clamp(20px, 1.35vw, 26px); height: clamp(20px, 1.35vw, 26px); }
  .card.reel :global(.deck) {
    flex: none;
    height: round(down, 100% + var(--pad) * .7, 1px);
    grid-template-rows: minmax(0, round(133.34cqw, 1px)) minmax(48px, 1fr);
  }
  .card.reel :global(.deck-step) { flex: none; width: clamp(44px, 2.6vw, 50px); }
  .set { display: flex; flex: 1; align-items: center; gap: .6em; min-width: 0; min-height: 48px; border-radius: var(--control); text-align: left; }
  .set:active { background: var(--high); }
  .set :global(svg), .kicker { color: var(--muted); }
  .about { display: grid; flex: 1; min-width: 0; line-height: 1.2; }
  .about > * { overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
  .kicker { font-size: max(12px, .74em); }
  .kicker > span::after { content: ' ·'; }
  .name { font-size: 1.05em; font-weight: 600; }
  /* The smaller wall display: the name may take two lines. */
  @container (width < 330px) {
    .set { gap: .4em; }
    .kicker > span { display: none; }
    .name { font-size: 14px; line-height: 1.1; white-space: normal; max-height: 2.2em; }
  }
  @container (width < 250px) { .set > :global(svg) { display: none; } }
  /* A row with no room for a picture keeps the name and the buttons. */
  @container (height < 110px) {
    .card.reel :global(.deck) { grid-template-rows: 0 1fr; height: 100%; }
    .reel :global(.deck-view) { visibility: hidden; }
  }
  /* The settings sheet: a wide Pause between two arrows. */
  .reel:not(.card) { margin-bottom: -4px; }
  .reel:not(.card) :global(.deck-bar) { flex-wrap: wrap; gap: 10px; padding-top: 19px; }
  .reel:not(.card) :global(.deck-step) { width: 19%; border-radius: var(--control); }
  .reel:not(.card) :global(.deck-step:nth-last-child(2)) { flex: 1; background: var(--primary); color: var(--on-primary); }
  .reel:not(.card) :global(.deck-step:nth-last-child(2) svg) { display: none; }
  .reel:not(.card) :global(.deck-step:nth-last-child(2)::after) { content: attr(aria-label); }
  p { width: 100%; }
</style>
