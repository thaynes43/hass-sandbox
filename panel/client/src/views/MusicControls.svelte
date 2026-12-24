<script lang="ts">
  import { onMount, untrack, type Snippet } from 'svelte'
  import { cardEpoch, cardRequest } from '../core/card-actions.ts'
  import { doing, labels, lastPlayers, mayAct, musicSheet, playerEntry, type Operation, type Player } from '../core/music-sheet.ts'
  import { restingPlayer } from '../core/music-rest.ts'
  import { nowPlaying } from '../core/now-playing.ts'
  import type { Entry } from '../core/view-model.ts'
  import { assistant, detail, foreground, route, session, themeOpen } from '../shell/runtime.ts'
  import DeviceActions from './DeviceActions.svelte'
  import KeyRows from './KeyRows.svelte'
  import MusicDeck from './MusicDeck.svelte'
  import MusicLaunch from './MusicLaunch.svelte'

  let { entry, board }: { entry: Entry; board: Snippet<[Entry, Snippet?]> } = $props()

  const home = route.get().kind === 'home'
  const live = session.state
  const layer = detail.get()
  // Only this opening of the sheet may act, and only while it is the layer in front.
  const sheet = musicSheet(untrack(() => entry.key),
    () => home && detail.get() === layer && !assistant.get() ? cardEpoch() : undefined, cardRequest, window.location.origin)

  // A display that only looks gets the board as the read-only build shows it. A control display
  // keeps its keys, grey, while the connection is away, also when the sheet is opened then.
  const last = { acts: layer?.acts }
  const acts = $derived(last.acts = mayAct($live, last.acts))

  onMount(() => {
    const stops = [live, detail, themeOpen, foreground, assistant].map(each => each.subscribe(sheet.sync))
    // Speakers outside this view are only reported on a card read.
    const timer = window.setInterval(() => void sheet.read(), 3000)
    return () => {
      window.clearInterval(timer)
      for (const stop of stops) stop()
      sheet.close()
    }
  })
  const reading = $derived(JSON.stringify([entry.state, entry.attributes, entry.muted]))
  $effect(() => {
    if (reading) void sheet.read()
  })

  const player = $derived($sheet.current)
  // Home reports its own speaker sooner, with its cover. Every other one comes from the read.
  const shown = $derived(!player || player.home === entry.key ? entry : playerEntry(player))
  const ready = $derived(player && 'grants' in $live ? player : restingPlayer(entry, false))
  // The list and the launch have their places from the start, so that the answer moves no key. Until it is
  // there they are grey and inert: the list as the last answer had it, and empty the first time.
  // A sheet that has ended waits for nothing any more.
  const asking = $derived(!$sheet.players.length && !sheet.ended())
  // The same holds for the rows of keys: the last ones, until this speaker's own are there.
  const rows = $derived((player ?? lastPlayers.find(each => each.home === entry.key))?.keys)
  let preview = $state.raw('')
  const note = $derived(preview || ($sheet.pending ? doing[$sheet.pending] : $sheet.note))
  const act = (target: Player, op: Operation, percent?: number, since?: number) => void sheet.act(target, op, percent, since)

  function line(option: Player) {
    const now = nowPlaying(playerEntry(option))
    return [now.title || now.state, option.muted && 'Muted'].filter(Boolean).join(' · ')
  }
</script>

{#snippet controls()}
  <section class="controls" aria-label="Music controls">
    {#if player && $sheet.confirming}
      <div class="foot">
        <button type="button" class="chip fail" data-testid="music-confirm" onclick={() => act(player, 'off')}>Turn off {player.label}?</button>
        <button type="button" class="chip" data-testid="music-cancel" onclick={() => sheet.select(player.id)}>Cancel</button>
      </div>
    {:else}
      {#if rows}
        <div class="rows" inert={asking}>
          <KeyRows {rows} of={ready.label} asked={$sheet.choice && { [$sheet.choice.op]: $sheet.choice.value }}
            press={(row, value, more) => void sheet.act(ready, 'key', undefined, undefined, { op: row.op ?? value, value, args: more?.with, says: more?.says, miss: more?.miss })} />
        </div>
      {/if}
      {#key ready.id}<MusicDeck player={ready} view={$sheet} {act} preview={text => preview = text} />{/key}
      <div class="foot">
        <p class="muted" role="status" data-testid="music-note">{note}</p>
        {#each ready.actions.filter(op => op === 'on' || op === 'off') as op (op)}
          <button type="button" class="chip" data-testid="media-{op}" disabled={$sheet.sending} onclick={() => act(ready, op)}>{labels[op]}</button>
        {/each}
        {#if asking || $sheet.launcher}
          <div inert={asking}><MusicLaunch address={() => $sheet.launcher} /></div>
        {/if}
      </div>
    {/if}
  </section>
{/snippet}

{#if home && acts}
  <div class="music-sheet">
    {@render board(shown, controls)}
    <section class="speakers" aria-label="Speakers" inert={asking}>
      {#each asking ? lastPlayers : $sheet.players as option (option.id)}
        <button type="button" class="card speaker" data-testid="music-player" data-state={option.state}
          aria-pressed={player ? option.id === player.id : option.home === entry.key} disabled={$sheet.sending} onclick={() => sheet.select(option.id)}>
          <span class="name">{option.label}</span>
          <span class="muted">{line(option)}</span>
          {#if option.percent !== null}<span class="level">{option.percent}%</span>{/if}
        </button>
      {/each}
    </section>
  </div>
{:else}
  {#snippet roomActions()}<DeviceActions {entry} />{/snippet}
  {@render board(entry, home ? undefined : roomActions)}
{/if}

<style>
  .music-sheet { display: flex; flex: 1; gap: 14px; min-height: 0; }
  .controls { display: grid; flex: none; gap: 8px; }
  /* One column: the keys' two, for the Home card, would let the note beside the launch push it about. */
  .controls :global(.deck) { --key: 64px; --knob: 30px; grid-column: 1; gap: 10px; }
  .rows { display: grid; gap: 8px; }
  .rows :global(section > div) { max-height: min(200px, 22vh); overflow-y: auto; }
  .foot { display: flex; align-items: center; gap: 12px; min-height: 56px; }
  .foot p { flex: 1; min-width: 0; font: var(--detail); }
  .foot .chip { min-height: 56px; padding-inline: 22px; }
  .foot :global(.launch) { min-height: 56px; padding-inline: 26px; font-size: 18px; }
  .foot .fail { flex: 1; }
  [inert] { opacity: .4; }

  .speakers {
    display: grid;
    flex: 0 0 36%;
    grid-auto-rows: minmax(52px, 84px);
    gap: 6px;
    overflow-y: auto;
    overscroll-behavior: contain;
  }
  .speaker {
    display: grid;
    grid-template: 'name level' auto 'line level' auto / minmax(0, 1fr) auto;
    align-content: center;
    gap: 0 14px;
    padding: 4px 18px;
    touch-action: pan-y;
  }
  .speaker > span { overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
  .name { font: 500 18px/1.3 var(--font); }
  .speaker > .muted { font: 400 15px/1.3 var(--font); }
  .level { grid-area: level; align-self: center; font: 500 18px/1.2 var(--font); }
  .speaker[aria-pressed='true'] { background: var(--selected); color: var(--on-selected); box-shadow: inset 0 0 0 2px var(--primary); }
  .speaker[aria-pressed='true'] > .muted { color: inherit; }
  .speaker[data-state='unavailable']:not([aria-pressed='true']) { opacity: .6; }
  .speaker:active { box-shadow: inset 0 0 0 3px var(--primary); }
  .speaker:focus-visible { outline: 3px solid var(--primary); outline-offset: -3px; }
  @media (max-height: 850px) {
    .controls :global(.deck) { --key: 56px; }
    .foot, .foot .chip, .foot :global(.launch) { min-height: 50px; }
  }
</style>
