<script module lang="ts">
  import type { CountdownFace, CountdownPin } from '../core/countdown-view.ts'

  type Pins = Readonly<Record<string, CountdownPin | null>>

  // A missing selection leaves only a notice. Even if the event returns,
  // this sheet follows the publisher until the reader chooses again.
  export function reconcilePins(pins: Pins, faces: readonly CountdownFace[]): Pins {
    let next: Record<string, CountdownPin | null> | undefined
    for (const key of Object.keys(pins)) {
      if (pins[key] && !faces.some(face => face.sheet.entry.key === key && !face.live)) {
        next ??= { ...pins }
        next[key] = null
      }
    }
    return next ?? pins
  }
</script>

<script lang="ts">
  import FactCard from './FactCard.svelte'
  import CountdownSettings from './CountdownSettings.svelte'
  import Photo from './Photo.svelte'
  import {
    countdownFace, countdownPin, countdownSheets, countdownStep, countdownTurns,
  } from '../core/countdown-view.ts'
  import { keyStep, swipeStep, type KeyPress } from '../core/notice-view.ts'
  import { type Entry } from '../core/view-model.ts'
  import Icon from '../shell/Icon.svelte'

  interface Props {
    entries: readonly Entry[]
    now: number
  }

  // The remaining time is the publisher's text, so readings move only
  // when the live view or clock does. A tap, a swipe or an arrow key chooses which
  // countdown is featured on this display, and nothing is sent.
  const { entries, now }: Props = $props()
  let managing = $state.raw(false)
  let pins: Pins = $state.raw({})
  let root: { checkVisibility?: (options?: { visibilityProperty?: boolean }) => boolean } | undefined = $state.raw()
  let touch: globalThis.PointerEvent | null = null
  const faces = $derived(countdownSheets(entries, now).map((sheet) =>
    countdownFace(sheet, Object.hasOwn(pins, sheet.entry.key) ? pins[sheet.entry.key] : null)))

  $effect(() => {
    const next = reconcilePins(pins, faces)
    if (next !== pins) pins = next
  })

  function place(key: string, pin: CountdownPin | null): void {
    const next = { ...pins, [key]: pin }
    if (!pin) delete next[key]
    pins = next
  }

  function turn(face: CountdownFace, step: number): void {
    if (step && countdownTurns(face)) place(face.sheet.entry.key, countdownStep(face, step))
  }

  function onkeydown(event: KeyPress & { preventDefault: () => void }): void {
    if (managing) return
    const step = keyStep(event)
    const face = faces.find(countdownTurns)
    // The theme picker covers this view without unmounting it: a hidden list does not turn.
    if (!step || !face || root?.checkVisibility?.({ visibilityProperty: true }) === false) return
    event.preventDefault()
    turn(face, step)
  }

  // A mouse keeps its drag for selecting text. A vertical move scrolls and ends here as a cancel.
  function down(event: globalThis.PointerEvent): void {
    touch = event.isPrimary && event.pointerType !== 'mouse' ? event : null
  }

  function up(face: CountdownFace, event: globalThis.PointerEvent): void {
    const start = touch
    touch = null
    if (start?.pointerId === event.pointerId) turn(face, swipeStep(event.clientX - start.clientX, event.clientY - start.clientY))
  }
</script>

<svelte:window {onkeydown} />

{#if import.meta.env.VITE_PANEL_CONTROLS === '1'}
  <CountdownSettings available={faces.length === 1 && faces[0].sheet.reading.tone !== 'na'} {managing} manage={open => managing = open} />
{/if}
{#if !managing}
<div class="page scroll" data-testid="countdown-detail" bind:this={root}>
  {#each faces as face (face.sheet.entry.key)}
    {@const { entry, reading, rows, active, count, missed } = face.sheet}
    {@const { shown, live } = face}
    {#if rows.length === 0}
      <FactCard {entry} {now} {reading} />
    {:else}
      <article class="sheet" class:split={shown !== null} data-testid="detail-{entry.key}">
        {#if shown}
          <div
            class="card hero feature"
            role="group"
            aria-label="Countdown {face.at + 1} of {rows.length}"
            data-testid="countdown-active"
            data-view={live ? 'live' : 'browse'}
            onpointerdown={down}
            onpointerup={(event) => up(face, event)}
            onpointercancel={() => (touch = null)}
          >
            {#if faces.length === 1 && shown.art}
              <Photo art revision={shown.art} />
            {/if}
            <span class="tag">{shown.active ? 'Active countdown' : 'Selected countdown'}</span>
            <p class="name">{shown.title}</p>
            {#if shown.subtitle}
              <p class="title" data-testid="countdown-subtitle">{shown.subtitle}</p>
            {/if}
            <p class="count" class:warn={shown.now}>{shown.text}</p>
            {#if shown.when}
              <p class="title">{shown.when}</p>
            {/if}
            {#if countdownTurns(face)}
              <nav aria-label="{entry.label} selection">
                <button type="button" class="chip step" aria-label="Previous countdown" data-testid="countdown-previous" onclick={() => turn(face, -1)}>
                  <Icon name="back" />
                </button>
                <span data-testid="countdown-position">{face.at + 1} of {rows.length}</span>
                <button type="button" class="chip step" aria-label="Next countdown" data-testid="countdown-next" onclick={() => turn(face, 1)}>
                  <Icon name="next" />
                </button>
                {#if !live}
                  <button type="button" class="chip step" data-testid="countdown-live" onclick={() => place(entry.key, null)}>
                    <Icon name="undo" />{active ? 'Show active' : 'Clear selection'}
                  </button>
                {/if}
              </nav>
            {/if}
          </div>
        {/if}
        <div class="list">
          <div class="line all">
            <h2 class="grow ell">{entry.label}</h2>
            <span class="muted">{count}</span>
          </div>
          {#if pins[entry.key] === null}
            <p class="muted all" role="status" data-testid="countdown-lost">Your selection ended when the countdown left the list.</p>
          {/if}
          {#each rows as row, at (row.index)}
            <button
              type="button"
              class="card row"
              class:tint={row.active}
              class:chosen={at === face.at}
              aria-pressed={at === face.at}
              data-testid="countdown-row"
              onclick={() => place(entry.key, countdownPin(row))}
            >
              <span class="grow">
                <span class="title">{row.title}</span>
                {#if row.subtitle}
                  <span>{row.subtitle}</span>
                {/if}
                {#if row.when}
                  <span class:muted={!row.active}>{row.when}</span>
                {/if}
              </span>
              {#if row.active}
                <span class="tag">Active</span>
              {/if}
              <span class="left" class:warn={row.now}>{row.text}</span>
            </button>
          {/each}
          {#if missed}
            <p class="muted all">{missed}</p>
          {/if}
        </div>
      </article>
    {/if}
  {:else}
    <p class="card muted">This is no longer reported.</p>
  {/each}
</div>
{/if}

<style>
  /* Takes the place of the detail sheets: one scrolling column under the Back header. */
  .page {
    display: flex;
    flex: 1;
    flex-direction: column;
    gap: var(--gap);
    min-height: 0;
  }

  .page > :global(*) {
    flex: none;
  }

  .page > :global(.card) {
    max-width: 920px;
  }

  .sheet {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
    gap: var(--gap);
    align-items: start;
  }

  .split {
    grid-template-columns: minmax(0, 5fr) minmax(0, 7fr);
  }

  /* The countdown on the Home card stays in view while the others scroll past it. */
  .feature {
    position: sticky;
    top: 0;
    display: flex;
    flex-direction: column;
    align-items: flex-start;
    gap: clamp(6px, 1vh, 12px);
    padding: 1.4vh 1vw;
    overflow-wrap: anywhere;
    touch-action: pan-y;
  }

  .feature :global(.art) { height: clamp(110px, 44vh - 173px, 320px); pointer-events: none; }

  .name {
    font: 600 clamp(28px, 3vw, 48px)/1.16 var(--font);
    letter-spacing: -1.5px;
  }

  .count {
    font: 600 clamp(38px, 3.6vw, 72px)/1.18 var(--font);
    letter-spacing: -1px;
    border-radius: var(--card);
  }

  .count.warn {
    padding: 0 28px;
  }

  nav {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 12px;
    font: var(--title);
  }

  .step {
    background: var(--high);
    color: var(--ink);
  }

  .list {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 12px var(--gap);
  }

  .split > .list {
    grid-template-columns: minmax(0, 1fr);
  }

  .all {
    grid-column: 1 / -1;
  }

  .row {
    gap: 16px;
    min-height: 96px;
    padding: 16px 24px;
    overflow-wrap: anywhere;
  }

  .row > .grow > span {
    display: block;
  }

  /* The featured row has an edge as well as its place in the card beside it. */
  .chosen {
    box-shadow: inset 6px 0 0 var(--primary);
  }

  .left {
    flex: none;
    max-width: 50%;
    border-radius: var(--control);
    font: var(--value);
    text-align: right;
  }

  .left.warn {
    padding: 4px 16px;
  }
</style>
