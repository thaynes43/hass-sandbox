<script lang="ts">
  import Facts from './Facts.svelte'
  import NoticeActions from './NoticeActions.svelte'
  import Photo from './Photo.svelte'
  import { cardEpoch } from '../core/card-actions.ts'
  import { holdPin, noticeSheet, priorityText, stepPin, type NoticeSheet, type Pin } from '../core/notice-detail.ts'
  import { keyStep, lifetimeText, swipeStep, type KeyPress } from '../core/notice-view.ts'
  import { attributeRows } from '../core/attribute-rows.ts'
  import type { Entry } from '../core/view-model.ts'
  import Icon from '../shell/Icon.svelte'

  let { entries, now }: { entries: readonly Entry[]; now: number } = $props()

  // Read once, as the sheet opens. A viewer has none and keeps the read-only sheet.
  const epoch = import.meta.env.VITE_PANEL_CONTROLS === '1' ? cardEpoch() : undefined

  // The reader's place per sensor. A sensor with no place follows the display.
  let pins: Readonly<Record<string, Pin | null>> = $state.raw({})
  // The sensor the arrow keys turn: the one last touched or focused, else the first with more than one text.
  let current: string | null = null
  let root: { checkVisibility?: (options?: { visibilityProperty?: boolean }) => boolean } | undefined = $state.raw()
  let touch: globalThis.PointerEvent | null = null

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

  // A mouse keeps its drag for selecting text. The stage pans up and down natively, so a
  // vertical move scrolls the text and ends here as a cancel.
  function down(key: string, event: globalThis.PointerEvent): void {
    current = key
    touch = event.isPrimary && event.pointerType !== 'mouse' ? event : null
  }

  function up(sheet: NoticeSheet, event: globalThis.PointerEvent): void {
    const start = touch
    touch = null
    if (!start || start.pointerId !== event.pointerId) return
    const delta = swipeStep(event.clientX - start.clientX, event.clientY - start.clientY)
    if (delta) turn(sheet, delta)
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
      {@const priority = priorityText(shown.priority)}
      {@const lifetime = lifetimeText(shown, now)}
      <article
        class="card notice"
        data-testid="detail-{entry.key}"
        data-tone={reading.tone}
        data-view={sheet.live ? 'live' : 'browse'}
        data-index={sheet.index}
        data-count={count}
        onfocusin={() => (current = entry.key)}
      >
        <div class="line top">
          <h2 class="grow ell">{entry.label}</h2>
          {#if sheet.summary}
            <span class="summary muted ell" data-testid="notice-summary">{sheet.summary}</span>
          {/if}
          {#if sheet.paused}
            <span class="tag" data-testid="notice-rotation-paused">Rotation paused</span>
          {/if}
          {#if sheet.live}
            <span class="chip tint" data-testid="notice-following"><Icon name="notifications" />Live</span>
            {#if count > 1}
              <button type="button" class="chip" data-testid="notice-hold" onclick={() => place(entry.key, holdPin(sheet))}>Hold here</button>
            {/if}
          {:else}
            <button type="button" class="chip primary" data-testid="notice-live" onclick={() => place(entry.key, null)}>
              <Icon name="undo" />Back to live
            </button>
          {/if}
        </div>
        {#if sheet.lost || pins[entry.key] === null}
          <div class="banner warn" role="status" data-testid="notice-lost">
            <Icon name="alert" />
            <span class="grow">The notice you were reading is no longer reported. This is the live view.</span>
            <button type="button" class="chip" data-testid="notice-lost-ok" onclick={() => place(entry.key, null)}>OK</button>
          </div>
        {/if}
        <div
          class="stage"
          class:active={shown.active}
          role="group"
          aria-label="Notice {sheet.index + 1} of {count}"
          data-testid="notice-stage"
          onpointerdown={(event) => down(entry.key, event)}
          onpointerup={(event) => up(sheet, event)}
          onpointercancel={() => (touch = null)}
        >
          <p class="line">
            {#if shown.active}
              <span class="tag mark" data-testid="notice-active"><Icon name="check" />On display now</span>
            {:else}
              <span class="mark muted" data-testid="notice-inactive">Not on display now</span>
            {/if}
            {#if priority}
              <span class="mark" class:tag={shown.priority === 100} class:muted={shown.priority !== 100} data-testid="notice-priority">{priority}</span>
            {/if}
            {#if lifetime}
              <span class="mark muted" data-testid="notice-lifetime">{lifetime}</span>
            {/if}
            <span class="count" data-testid="notice-position">{sheet.index + 1} of {count}</span>
          </p>
          <div class="caption">
            {#if sheets.length === 1 && shown.art}
              <Photo art revision={shown.art} />
            {/if}
            <div class="words scroll">
              <p
                class="text"
                class:xl={sheet.scale === 'xl'}
                class:lg={sheet.scale === 'lg'}
                data-testid="notice-text"
                aria-live="polite"
              >{shown.text}</p>
            </div>
          </div>
        </div>
        {#if count > 1}
          <nav class="line" aria-label="{entry.label} notices">
            <button
              type="button"
              class="chip step"
              data-testid="notice-previous"
              onclick={() => turn(sheet, -1)}
            >
              <Icon name="back" />Previous
            </button>
            <span class="pips" aria-hidden="true">
              {#each sheet.notices as notice, at (at)}
                <span class="pip" class:here={at === sheet.index} class:now={notice.active}></span>
              {/each}
            </span>
            <button
              type="button"
              class="chip step"
              data-testid="notice-next"
              onclick={() => turn(sheet, 1)}
            >
              Next<Icon name="next" />
            </button>
          </nav>
        {/if}
        {#if import.meta.env.VITE_PANEL_CONTROLS === '1' && controlled && epoch !== undefined}
          {@const onDisplay = sheet.notices[sheet.activeIndex]}
          <NoticeActions
            {epoch}
            {count}
            live={{ paused: sheet.paused, text: onDisplay?.text, createdAt: onDisplay?.createdAt }}
            onDisplay={shown.active}
            ondismissed={() => place(entry.key, null)}
          />
        {/if}
      </article>
    {:else}
      <article class="card fact plain" data-testid="detail-{entry.key}" data-tone={reading.tone} data-view={sheet.mode}>
        <h2>{entry.label}</h2>
        <p class={reading.note ? 'full' : 'big'}>{reading.value}</p>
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

  .notice,
  .stage {
    display: flex;
    flex-direction: column;
    gap: 12px;
  }

  .notice {
    overflow-wrap: anywhere;
  }

  .top,
  nav {
    flex: none;
    min-height: var(--tap);
  }

  .summary {
    flex: 0 1 40%;
    text-align: right;
  }

  /* The text sits on a raised stage. Its edge is the second sign, after the words, of what is on display. */
  .stage {
    flex: 1;
    min-height: 0;
    padding: 16px 24px 20px;
    background: var(--high);
    border-left: 8px solid var(--line);
    border-radius: var(--control);
    touch-action: pan-y;
  }

  .stage.active {
    border-left-color: var(--primary);
  }

  .mark {
    display: flex;
    align-items: center;
    gap: 6px;
    font: var(--label);
  }

  .count {
    font: var(--title);
    white-space: nowrap;
  }

  .caption {
    display: grid;
    flex: 1;
    grid-template: minmax(0, 1fr) / minmax(0, 1fr);
    min-height: 0;
  }

  .caption:has(:global(img.art)) {
    grid-template-columns: minmax(0, 2fr) minmax(0, 3fr);
    gap: 24px;
  }

  .caption :global(img.art) {
    height: 100%;
    align-self: center;
    object-fit: contain;
    pointer-events: none;
  }

  .words {
    min-width: 0;
    min-height: 0;
    align-content: safe center;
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

  /* A chip is the card's own color, so the two steps take the raised one to stay visible on it. */
  .step {
    flex: none;
    min-width: 200px;
    background: var(--high);
  }

  /* One mark per text: the wide one is the text shown, the filled one is on display. */
  .pips {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: center;
    gap: 6px;
    min-width: 0;
  }

  .pip {
    width: 12px;
    height: 12px;
    border: 2px solid var(--muted);
    border-radius: var(--pill);
  }

  .pip.here {
    width: 36px;
    border-color: var(--ink);
    background: var(--ink);
  }

  .pip.now {
    border-color: var(--primary);
    background: var(--primary);
  }
</style>
