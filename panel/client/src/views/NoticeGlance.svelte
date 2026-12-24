<script lang="ts">
  import type { Snippet } from 'svelte'
  import { tileEpoch } from '../core/card-epoch.ts'
  import { lifetimeText, noticeCard, noticePictures, type NoticeHold, type NoticeSlide } from '../core/notice-view.ts'
  import type { Entry } from '../core/view-model.ts'
  import Icon from '../shell/Icon.svelte'
  import { homeActs } from '../shell/runtime.ts'
  import Carousel from './Carousel.svelte'
  import { firstTouch } from './device-press.ts'

  // Home's Notifications: the picture, its words and the publisher's own buttons. A control display
  // turns, pauses and dismisses for every display, as the deployed card does. The gateway checks
  // each request. A viewer turns and pauses its own card only.
  let { entries, now, open, 'data-testid': hook }: {
    entries: readonly Entry[]
    now: number
    open: () => void
    'data-testid': string
  } = $props()

  // Turning by hand, or pausing, holds the choice as long as the publisher's own pause does.
  const HOLD_MS = 600_000
  // A tap this soon after another notice came on screen may have been meant for the one before it.
  const SETTLE_MS = 700
  let hold: NoticeHold | null = $state.raw(null)
  // The slide on screen. The publisher's own can be a picture behind, so words and buttons go by this one.
  let slide: NoticeSlide | undefined = $state.raw()
  let turned = 0
  const last = $derived(slide?.key)
  const card = $derived(noticeCard(entries, now, hold, last))
  const acts = $derived(import.meta.env.VITE_PANEL_CONTROLS === '1' && $homeActs)
  const stopped = $derived(!!card && (card.held || (acts && card.paused)))

  function seen(next: NoticeSlide): void {
    if (next.key !== last) turned = Date.now()
    slide = next
  }

  $effect(() => {
    // Once every display is paused here, this one follows them again.
    if (hold && (!card?.held || (acts && card.paused && card.activeAt === card.at))) hold = null
  })

  // What a control display does on every display too. The code comes with the first touch that needs it.
  const sender = import.meta.env.VITE_PANEL_CONTROLS === '1' ? firstTouch(() => import('../core/notice-share.ts'), () => {}) : undefined
  /** Undefined when nothing was sent: on a viewer, without the code, or once the session of the press has gone. */
  function share<T>(act: (tile: ReturnType<typeof import('../core/notice-share.ts').share>) => T): Promise<Awaited<T> | undefined> | undefined {
    if (!acts) return
    const epoch = tileEpoch()
    return sender?.press(({ share }) => act(share(epoch)), () => tileEpoch() === epoch)
  }

  function choose(to = slide, alone?: boolean): void {
    if (!card || !to?.notice) return
    hold = { key: card.entry.key, id: to.id, until: Date.now() + HOLD_MS }
    // The card keeps its own place, so a turn that is not shared needs no message.
    if (!alone) void share((tile) => tile.show(to.notice!))
  }

  function play(): void {
    hold = null
    void share((tile) => tile.play())
  }

  // Bound when the finger lands, so a notice that turns before it lifts is not the one dismissed.
  // None is a tap that came too soon. A key press has no finger, so it means the notice on screen.
  let aim: NoticeSlide | undefined
  let note: { key: string; text: string; busy?: boolean } | undefined = $state.raw()
  async function dismiss(event: globalThis.MouseEvent): Promise<void> {
    const to = event.detail ? aim : slide
    const { key } = to ?? slide!
    if (!to) {
      // Held on this display alone, so nothing stays paused elsewhere once it is dismissed.
      choose(slide, true)
      note = { key, text: 'This one just came up. Tap again to dismiss it.' }
      return
    }
    note = { key, text: 'Dismissing…', busy: true }
    const text = await share((tile) => tile.clear(to.notice!)) ?? 'Not dismissed. Try again in a moment.'
    note = text ? { key, text } : undefined
  }
</script>

{#snippet foot(dots: Snippet)}
  <span class="life">{slide?.notice && lifetimeText(slide.notice, now)}{@render dots()}</span>
{/snippet}

{#if card}
  <div class="card group notices" data-testid={hook} data-slot="home.notifications" data-count={entries.length}
    role="presentation" onclick={event => { if (!(event.target as globalThis.Element).closest('button')) open() }}>
    <Carousel slides={card.slides} at={card.at} label="Notifications" icon="notifications" store={noticePictures} tap={open}
      turn={(_, to) => choose(to)} {seen} paused={stopped} foot={slide?.notice && foot}
      pause={card.slides.length > 1 ? () => stopped ? play() : choose() : undefined}>
      {#snippet children({ text })}
        <span class="words" class:many={card.slides.length > 1} data-testid="notice-glance"><span class="text">{text}</span></span>
      {/snippet}
    </Carousel>
    {#if acts && slide?.notice}
      <div class="controls">
        <button type="button" class="clear" aria-label="Dismiss on every display" data-testid="notice-clear" disabled={note?.busy}
          onpointerdown={() => { sender?.wake(); aim = !card.held && Date.now() - turned < SETTLE_MS ? undefined : slide }} onclick={dismiss}><Icon name="trash" /></button>
        {#if note?.key === slide.key}<span class="tag" role="status" data-testid="notice-note">{note.text}</span>{/if}
      </div>
    {/if}
  </div>
{/if}

<style>
  .notices { position: relative; container: notices / size; }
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
  .controls { position: absolute; top: 6px; left: 6px; display: flex; align-items: center; gap: 6px; max-width: calc(100% - 12px); }
  .clear, .tag { background: var(--surface); color: var(--ink); }
  .clear { display: grid; flex: none; place-items: center; width: 48px; min-width: 0; height: 48px; min-height: 0; border-radius: 50%; opacity: .9; }
  .clear:active { background: var(--high); opacity: 1; }
  .tag { white-space: normal; }
  /* A flat place has one row: the bin, the words and the arrows. A narrow one keeps the words, and the sheet has the rest. */
  @container notices (height < 130px) {
    .notices > :global(.deck) { grid-template: minmax(0, 1fr) / minmax(0, 1fr) auto; }
    .notices :global(:is(.deck-none, img)), .life { display: none; }
    .notices :global(.deck-slide) { grid-template: 0 minmax(0, 1fr) / minmax(0, 1fr); }
    .words { align-self: center; height: auto; }
    .notices:has(.controls) .words { padding-left: 60px; }
    .text { -webkit-line-clamp: 2; line-clamp: 2; }
    .controls { top: calc(50% - 24px); }
  }
  @container notices (height < 130px) and (width < 320px) {
    .notices :global(.deck-bar), .controls { display: none; }
    .notices:has(.controls) .words { padding-left: var(--pad); }
  }
</style>
