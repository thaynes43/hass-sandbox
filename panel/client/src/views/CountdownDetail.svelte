<script module lang="ts">
  import type { CountdownFace, CountdownPin } from '../core/countdown-sheet.ts'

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
  import Carousel from './Carousel.svelte'
  import CountdownSettings from './CountdownSettings.svelte'
  import CountdownWords from './CountdownWords.svelte'
  import Photo from './Photo.svelte'
  import {
    countdownFace, countdownPin, countdownSheets, countdownStep, countdownTurns, sceneOf,
  } from '../core/countdown-sheet.ts'
  import { link } from '../core/card-actions.ts'
  import { countdownScenes } from '../core/countdown-view.ts'
  import { sheetKeys } from '../core/first-read.ts'
  import { keyStep, type KeyPress } from '../core/notice-detail.ts'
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
  const keys = sheetKeys(link)
  let pins: Pins = $state.raw({})
  let root: { checkVisibility?: (options?: { visibilityProperty?: boolean }) => boolean } | undefined = $state.raw()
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
</script>

<svelte:window {onkeydown} />

{#if import.meta.env.VITE_PANEL_CONTROLS === '1'}
  {#if $keys}
    <CountdownSettings keys={$keys} available={faces.length === 1 && faces[0].sheet.reading.tone !== 'na'} {managing} manage={open => managing = open} />
  {/if}
{/if}
{#if !managing}
<div class="page scroll" data-testid="countdown-detail" bind:this={root}>
  {#each faces as face (face.sheet.entry.key)}
    {@const { entry, reading, rows, active, count } = face.sheet}
    {@const { shown, live } = face}
    {#if rows.length === 0}
      <FactCard {entry} {now} {reading} />
    {:else}
      <article class="sheet" class:split={shown !== null} data-testid="detail-{entry.key}">
        {#if shown}
          {@const scenes = countdownScenes(rows)}
          <div class="card feature" role="group" aria-label="Countdown {face.at + 1} of {rows.length}"
            data-testid="countdown-active" data-view={live ? 'live' : 'browse'}>
            <div class="stage">
              <Carousel slides={scenes} at={sceneOf(scenes, shown)} icon="countdown"
                label="{entry.label} selection" turn={(step) => turn(face, step)}>
                {#snippet children({ row })}<CountdownWords {row} />{/snippet}
                {#snippet foot()}
                  <span class="grow">
                    <span class="title">{shown.when || shown.title}</span>
                    <span class="muted" data-testid="countdown-position">{shown.active ? 'On Home now' : 'Selected here'} · {face.at + 1} of {rows.length}</span>
                  </span>
                  {#if !live}
                    <button type="button" class="chip" data-testid="countdown-live" onclick={() => place(entry.key, null)}>
                      <Icon name="undo" />{active ? 'Show active' : 'Clear selection'}
                    </button>
                  {/if}
                {/snippet}
              </Carousel>
            </div>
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
              <span class="thumb">
                {#if row.art}<Photo revision={row.art} />{:else}<Icon name="countdown" />{/if}
              </span>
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
  }

  /* The whole picture, in the shape of the Home card. */
  .stage :global(.deck) { height: auto; gap: 12px; }
  .stage :global(.deck-view) { aspect-ratio: 460 / 269; border-radius: var(--inner); }
  .stage :global(.deck-slide) { container-type: size; grid-template: 100% / 100%; }
  .stage :global(.deck-slide > *) { grid-area: 1 / 1; }
  /* The arrows stand under a finger that taps on through the list: only the words beside them grow, and only downwards. */
  .stage :global(.deck-bar) { align-items: start; gap: 8px; min-height: 56px; }
  .stage :global(.deck-step) { margin-top: 8px; }
  .stage .grow > span { display: block; }

  .thumb {
    display: grid;
    flex: none;
    place-items: center;
    width: 108px;
    height: 64px;
    overflow: hidden;
    border-radius: var(--inner);
    background: var(--high);
    color: var(--muted);
  }

  .thumb :global(.art) { height: 100%; }
  .thumb > :global(svg) { width: 28px; height: 28px; }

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
    padding: 14px 20px 14px 14px;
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

  /* The name and the date keep one line each beside the time. */
  @media (max-height: 850px) {
    .split .row { gap: 12px; min-height: 84px; padding: 10px 14px 10px 10px; font-size: 18px; }
    .split .thumb { width: 92px; height: 54px; }
    .split .left { font-size: 26px; }
    .stage .title { font-size: 20px; }
    .stage .muted { font-size: 18px; }
  }
</style>
