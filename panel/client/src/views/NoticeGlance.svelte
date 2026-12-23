<script lang="ts">
  import type { Snippet } from 'svelte'
  import { lifetimeText, noticeCard, pinAt, type NoticeHold, type NoticeSlide } from '../core/notice-view.ts'
  import type { Entry } from '../core/view-model.ts'
  import { session } from '../shell/runtime.ts'
  import Carousel from './Carousel.svelte'

  // Home's Notifications: the picture, its words and the publisher's own buttons. A control display
  // moves every display, as the deployed card does. A viewer turns and pauses its own card only.
  let { entries, now, open, 'data-testid': hook }: {
    entries: readonly Entry[]
    now: number
    open: () => void
    'data-testid': string
  } = $props()

  // Turning by hand, or pausing, holds the choice as long as the publisher's own pause does.
  const HOLD_MS = 600_000
  const live = session.state
  let hold: NoticeHold | null = $state.raw(null)
  let last: string | undefined = $state.raw()
  const card = $derived(noticeCard(entries, now, hold, last))
  const slide = $derived(card?.slides[card.at])
  const acts = $derived(import.meta.env.VITE_PANEL_CONTROLS === '1' && 'grants' in $live && Array.isArray($live.grants) && $live.grants.length > 0)
  const stopped = $derived(!!card && (card.held || (acts && card.paused)))

  let NoticeControls = $state.raw<typeof import('./NoticeControls.svelte').default>()
  let shared: { show: (notice: NonNullable<NoticeSlide['notice']>) => void; play: () => void } | undefined = $state.raw()
  $effect(() => {
    if (import.meta.env.VITE_PANEL_CONTROLS === '1' && acts && !NoticeControls) {
      void import('./NoticeControls.svelte').then(module => NoticeControls = module.default, () => {})
    }
  })

  $effect(() => {
    if (slide) last = slide.key
    // Once every display is paused here, this one follows them again.
    if (hold && (!card?.held || (acts && card.paused && card.activeAt === card.at))) hold = null
  })

  function choose(to?: NoticeSlide): void {
    if (!card || !to?.notice) return
    const pin = pinAt(card.slides.map(({ notice }) => notice!), card.slides.indexOf(to))
    hold = pin && { key: card.entry.key, pin, until: Date.now() + HOLD_MS }
    shared?.show(to.notice)
  }

  function play(): void {
    hold = null
    shared?.play()
  }
</script>

{#snippet foot(dots: Snippet)}
  <span class="life">{slide?.notice && lifetimeText(slide.notice, now)}{@render dots()}</span>
{/snippet}

{#if card && slide}
  <div class="card group notices" data-testid={hook} data-slot="home.notifications" data-count={entries.length}>
    <Carousel slides={card.slides} at={card.at} label="Notifications" icon="notifications" tap={open}
      turn={(_, to) => choose(to)} paused={stopped} foot={slide.notice && foot}
      pause={card.slides.length > 1 ? () => stopped ? play() : choose(slide) : undefined}>
      {#snippet children({ text })}
        <span class="words" class:many={card.slides.length > 1} data-testid="notice-glance"><span class="text">{text}</span></span>
      {/snippet}
    </Carousel>
    {#if acts && NoticeControls}
      <NoticeControls bind:this={shared} {slide} held={card.held} choose={() => choose(slide)} />
    {/if}
  </div>
{/if}

<style>
  .notices { position: relative; }
  /* The picture reaches the card's edge. */
  .notices > :global(.deck) { flex: 1; height: auto; margin: calc(-1 * var(--pad)); }
  /* The same height for every notice, so the picture never changes size as they turn. */
  .many { height: 4.35em; }
  .words { padding: .45em var(--pad); }
  .life { display: grid; flex: 1; gap: 5px; min-width: 0; color: var(--muted); font-size: .78em; line-height: 1.25; text-wrap: balance; }
  .text {
    display: -webkit-box;
    font-size: .94em;
    font-weight: 500;
    line-height: 1.32;
    overflow: hidden;
    -webkit-box-orient: vertical;
    -webkit-line-clamp: 3;
    line-clamp: 3;
  }
  .notices :global(.deck-bar) { min-height: 2.4em; padding: 0 4px 0 var(--pad); }
</style>
