<script lang="ts">
  import type { Snippet } from 'svelte'
  import Carousel from './Carousel.svelte'
  import Facts from './Facts.svelte'
  import NoticeActions from './NoticeActions.svelte'
  import { link } from '../core/card-actions.ts'
  import { sheetKeys } from '../core/first-read.ts'
  import { ending } from '../core/opening.ts'
  import { holdPin, keyStep, noticeScale, noticeSheet, pinAt, priorityText, stepPin, type KeyPress, type NoticeSheet, type Pin } from '../core/notice-detail.ts'
  import { lifetimeText, noticePictures, noticeSlides } from '../core/notice-view.ts'
  import { attributeRows } from '../core/attribute-rows.ts'
  import type { Entry } from '../core/view-model.ts'
  import Icon from '../shell/Icon.svelte'

  let { entries, now }: { entries: readonly Entry[]; now: number } = $props()

  // A viewer has none and keeps the read-only sheet.
  const keys = import.meta.env.VITE_PANEL_CONTROLS === '1' ? sheetKeys(link) : undefined

  // The reader's place per sensor. A sensor with no place follows the display.
  let pins: Readonly<Record<string, Pin | null>> = $state.raw({})
  // The sensor the arrow keys turn: the one last touched or focused, else the first with more than one text.
  let current: string | null = null
  let root: { checkVisibility?: (options?: { visibilityProperty?: boolean }) => boolean } | undefined = $state.raw()

  const sheets = $derived(entries.map((entry) => noticeSheet(entry, now, Object.hasOwn(pins, entry.key) ? pins[entry.key] : null)))

  // The shared commands reach one publisher, so they show only beside its one list.
  const controlled = $derived(sheets.filter((sheet) => sheet.mode === 'list').length === 1)

  // Null is a dismissed selection awaiting acknowledgement. Forget the
  // selected text as soon as it leaves the feed, even if it returns later.
  $effect(() => {
    let next: Record<string, Pin | null> | undefined
    for (const key of Object.keys(pins)) {
      if (pins[key] && !sheets.some((sheet) => sheet.entry.key === key && !sheet.live)) {
        next ??= { ...pins }
        next[key] = null
      }
    }
    if (next) pins = next
  })

  function place(key: string, pin: Pin | null): void {
    const next = { ...pins, [key]: pin }
    if (!pin) delete next[key]
    pins = next
    current = key
  }

  // A step past either end goes round, as on the deployed card. Turning never pauses the publisher.
  /** Hold here and Back to live stand in the same place, so a quick second tap would undo the first. */
  function follow(key: string, pin: Pin | null): void {
    ending()
    place(key, pin)
  }

  function turn(sheet: NoticeSheet, delta: number): void {
    const pin = stepPin(sheet, delta)
    if (pin) place(sheet.entry.key, pin)
  }

  function onkeydown(event: KeyPress & { preventDefault: () => void }): void {
    const delta = keyStep(event)
    // The theme picker covers this view without unmounting it: a hidden list does not turn.
    if (!delta || root?.checkVisibility?.({ visibilityProperty: true }) === false) return
    const browsable = sheets.filter((sheet) => sheet.notices.length > 1)
    const sheet = browsable.find((candidate) => candidate.entry.key === current) ?? browsable[0]
    if (!sheet) return
    event.preventDefault()
    turn(sheet, delta)
  }
</script>

<svelte:window {onkeydown} />

<div class="notices" class:solo={sheets.length < 2} class:many={sheets.length > 2} data-testid="notice-detail" bind:this={root}>
  {#each sheets as sheet (sheet.entry.key)}
    {@const entry = sheet.entry}
    {@const reading = sheet.reading}
    {#if sheet.mode === 'list' && sheet.shown}
      {@const shown = sheet.shown}
      {@const count = sheet.notices.length}
      {@const slides = noticeSlides(sheet.notices)}
      <article
        class="card notice"
        data-testid="detail-{entry.key}"
        data-tone={reading.tone}
        data-view={sheet.live ? 'live' : 'browse'}
        data-index={sheet.index}
        data-count={count}
        onfocusin={() => (current = entry.key)}
        onpointerdown={() => (current = entry.key)}
      >
        <!-- The sheet is already called Notifications. A list has a name only where there are several. -->
        {#if sheets.length > 1}<h2 class="ell">{entry.label}</h2>{/if}
        {#if sheet.lost || pins[entry.key] === null}
          <div class="banner warn" role="status" data-testid="notice-lost">
            <Icon name="alert" />
            <span class="grow">The notice you were reading is no longer reported. This is the live view.</span>
            <button type="button" class="chip" data-testid="notice-lost-ok" onclick={() => place(entry.key, null)}>OK</button>
          </div>
        {/if}
        {#snippet foot(dots: Snippet)}
          <div class="foot">
            {#if import.meta.env.VITE_PANEL_CONTROLS === '1' && controlled && $keys}
              {@const onDisplay = sheet.notices[sheet.activeIndex]}
              {#key $keys}
                <NoticeActions
                  keys={$keys}
                  {count}
                  live={{ paused: sheet.paused, text: onDisplay?.text, createdAt: onDisplay?.createdAt }}
                  onDisplay={shown.active}
                  ondismissed={() => place(entry.key, null)}
                />
              {/key}
            {:else if sheet.paused}
              <span class="tag" data-testid="notice-rotation-paused">Rotation paused</span>
            {/if}
            {#if count > 1}
              {#if sheet.live}
                <button type="button" class="chip" data-testid="notice-hold" onclick={() => follow(entry.key, holdPin(sheet))}>Hold here</button>
              {:else}
                <button type="button" class="chip primary" data-testid="notice-live" onclick={() => follow(entry.key, null)}>
                  <Icon name="undo" />Back to live
                </button>
              {/if}
              {@render dots()}
              <span class="count" data-testid="notice-position">{sheet.index + 1} of {count}</span>
            {/if}
          </div>
        {/snippet}
        <!-- A turn here is the reader's own. Only the actions reach the other displays. -->
        <Carousel {slides} at={sheet.index} label="{entry.label} notices" icon="notifications" store={noticePictures} {foot}
          turn={(_, to) => { if (to) place(entry.key, pinAt(sheet.notices, slides.indexOf(to))) }}>
          {#snippet children({ text, notice })}
            {@const priority = priorityText(notice?.priority)}
            {@const lifetime = notice && lifetimeText(notice, now)}
            <span class="words scroll" class:alone={!notice?.art}>
              {#if notice?.active}
                <span class="tag" data-testid="notice-active"><Icon name="check" />On display now</span>
              {:else}
                <span class="mark" data-testid="notice-inactive">Not on display now</span>
              {/if}
              <span class="text {noticeScale(text)}" data-testid="notice-text">{text}</span>
              {#if lifetime}<span class="mark" data-testid="notice-lifetime">{lifetime}</span>{/if}
              {#if priority}
                <span class="{notice?.priority === 100 ? 'tag' : 'mark'}" data-testid="notice-priority">{priority}</span>
              {/if}
            </span>
          {/snippet}
        </Carousel>
      </article>
    {:else}
      <article class="card fact plain" data-testid="detail-{entry.key}" data-tone={reading.tone} data-view={sheet.mode}>
        <h2>{entry.label}</h2>
        <p class="{reading.note ? 'full' : 'big'}">{reading.value}</p>
        {#if reading.title !== entry.label}
          <p>{reading.title}</p>
        {/if}
        {#if reading.detail}
          <p class="muted">{reading.detail}</p>
        {/if}
        {#if sheet.mode === 'empty'}
          <p class="muted" data-testid="notice-none">No new notifications.</p>
        {/if}
        <Facts rows={attributeRows(entry, now)} />
      </article>
    {/if}
  {:else}
    <p class="card muted plain">This is no longer reported.</p>
  {/each}
</div>

<style>
  /* One sensor fills the sheet. Two share it side by side. More scroll in rows of two. */
  .notices {
    display: grid;
    flex: 1;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    grid-auto-rows: minmax(0, 1fr);
    gap: var(--gap);
    min-height: 0;
    overflow-y: auto;
    touch-action: pan-y;
  }

  .notices.solo {
    grid-template-columns: minmax(0, 1fr);
  }

  .notices.many {
    grid-auto-rows: minmax(440px, 1fr);
  }

  .plain {
    align-self: start;
  }

  .solo > .plain {
    max-width: 920px;
  }

  .notice {
    display: flex;
    flex-direction: column;
    gap: 12px;
    overflow-wrap: anywhere;
  }

  .notice > h2 {
    flex: none;
  }

  .notice > :global(.deck) {
    flex: 1;
    gap: 16px;
  }

  .notice :global(.deck-view) {
    border-radius: var(--inner);
  }

  /* Alone in the sheet, the words stand beside the picture. Side by side, they stay under it, as on Home. */
  .solo :global(.deck-slide) {
    grid-template: minmax(0, 1fr) / repeat(2, minmax(0, 1fr));
    gap: 32px;
  }

  .solo .words {
    grid-area: 1 / 2;
    align-content: safe center;
  }

  .solo :global(.deck-none),
  .solo :global(.deck-slide > img) {
    align-self: center;
    height: auto;
    max-height: 100%;
    aspect-ratio: 16 / 9;
    border-radius: var(--inner);
  }

  /* A notice without a picture has the whole width for its words. */
  .notice :global(.deck-slide:has(> .alone) > .deck-none) {
    display: none;
  }

  .solo .words.alone {
    grid-column: 1 / -1;
  }

  .words {
    display: grid;
    justify-items: start;
    gap: 16px;
    min-height: 0;
    text-align: left;
    touch-action: pan-y;
  }

  .words > .tag {
    display: flex;
    align-items: center;
    gap: 6px;
  }

  .mark {
    color: var(--muted);
    font: var(--label);
  }

  .text {
    max-width: 1280px;
    font: var(--title);
    white-space: pre-line;
  }

  .text.lg {
    font: var(--value);
  }

  .text.xl {
    font: var(--headline);
    letter-spacing: -1px;
  }

  .foot {
    display: flex;
    flex: 1;
    align-items: center;
    gap: 16px;
    min-width: 0;
    min-height: var(--tap);
  }

  .foot > :global(.actions) {
    flex: 1;
    order: 1;
  }

  /* The place dots keep one line: beside the actions' note and "Try again" at 1280x720 they stood on two rows. */
  .foot > :global(.deck-dots) {
    flex: none;
    order: 2;
    margin-left: auto;
  }

  .count {
    order: 3;
    font: var(--label);
    white-space: nowrap;
  }

  .foot > .chip {
    flex: none;
    background: var(--high);
  }

  .foot > .chip.primary {
    background: var(--primary);
  }

  .notice :global(.deck-step) {
    width: var(--tap);
    height: var(--tap);
  }
</style>
