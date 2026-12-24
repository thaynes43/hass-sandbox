<script lang="ts">
  import Icon from '../shell/Icon.svelte'
  import { nowPlaying } from '../core/now-playing.ts'
  import type { Entry } from '../core/view-model.ts'
  import { detail, session } from '../shell/runtime.ts'
  import MusicTile from './MusicTile.svelte'
  import Photo from './Photo.svelte'

  // The speaker, as every display sees it. A control display adds the row of keys and the
  // way into Music Assistant. The rest of the card opens the Music sheet.
  let { entry, count }: { entry: Entry; count: number } = $props()
  const live = session.state
  const playing = $derived(nowPlaying(entry))
  // The answer of the last good session. A reconnect must not make the card jump.
  let acts = $state.raw(false)
  $effect.pre(() => {
    if (import.meta.env.VITE_PANEL_CONTROLS === '1' && $live.phase === 'live' &&
        $live.available && !$live.stale && $live.viewId === 'home' && $live.requestedViewId === 'home') {
      acts = 'grants' in $live && Array.isArray($live.grants) && $live.grants.length > 0
    }
  })
  const said = $derived((playing.title ? [playing.status !== 'playing' && playing.state, entry.muted && 'Muted', playing.artist]
    : [playing.status === 'idle' ? 'Nothing playing' : playing.state, entry.muted && 'Muted']).filter(Boolean).join(' · '))
  let told = $state.raw('')
  const open = () => detail.set({ title: 'Music', group: 'music', acts })
</script>

<div class="card group speaker" data-testid="group-music" data-slot="home.music" data-count={count}
  role="presentation" onclick={event => { if (!(event.target as globalThis.Element).closest('button, .slider')) open() }}>
  <div class="board" class:acts>
    <button type="button" class="now" data-testid="music-glance" data-state={playing.status} data-tone={playing.tone}
      onclick={open}>
      <span class="cover" aria-hidden="true">
        <Icon name="speaker" />
        {#if entry.art}<Photo keep revision={entry.art} />{/if}
      </span>
      <span class="words">
        <span class="track">{playing.title || entry.label}</span>
        <span class="line">
          <span class="artist" role="status">{told || said}</span>
          {#if playing.title}<span class="source">{entry.label}</span>{/if}
        </span>
      </span>
    </button>
    {#if import.meta.env.VITE_PANEL_CONTROLS === '1' && acts}{#key entry.key}<MusicTile {entry} report={text => told = text} />{/key}{/if}
  </div>
</div>

<style>
  .group.speaker { container: speaker / size; }
  /* Three rows: the track, the launch and the keys. The cover stands beside the first two.
     A key paints 3px smaller than it is, so the last row can reach into the card's inset. */
  .board {
    --cover: min(100cqh, 40cqw);
    display: grid;
    height: 100%;
    grid-template: minmax(0, 1fr) / var(--cover) minmax(0, 1fr);
    column-gap: 12px;
  }
  .acts {
    --cover: calc(100cqh - 48px);
    height: calc(100% + 9px);
    grid-template: minmax(0, 1fr) 48px 54px / var(--cover) minmax(0, 1fr);
  }
  .acts :global(.deck) { --key: min(54px, 17cqw); }
  .now {
    grid-area: 1 / 1 / 2 / 3;
    display: grid;
    grid-template: minmax(0, 1fr) / subgrid;
    align-items: center;
    min-width: 0;
    min-height: 0;
    border-radius: var(--inner);
  }
  .acts .now { grid-row: 1 / 3; grid-template-rows: minmax(0, 1fr) 48px; }
  .cover {
    position: relative;
    grid-row: 1 / -1;
    display: grid;
    place-items: center;
    width: 100%;
    aspect-ratio: 1;
    overflow: hidden;
    border-radius: var(--inner);
    background: var(--high);
    color: var(--muted);
  }
  .cover :global(svg) { width: 60%; height: 60%; }
  .cover :global(img) { position: absolute; inset: 0; width: 100%; height: 100%; border-radius: 0; object-fit: cover; }
  .words { min-width: 0; line-height: 1.15; }
  .track {
    display: -webkit-box;
    overflow: hidden;
    font-size: clamp(13.5px, 1.5vh, 17px);
    font-weight: 550;
    -webkit-line-clamp: 2;
    line-clamp: 2;
    -webkit-box-orient: vertical;
    overflow-wrap: anywhere;
  }
  .line { display: flex; gap: 16px; color: var(--muted); font-size: clamp(12px, 1.25vh, 14px); }
  .line > span { overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
  .artist { flex: 1 1 auto; min-width: 4em; }
  .source { flex: none; max-width: 50%; }
  [data-state='playing'] .source { color: var(--primary); }
  .board:not(.acts) .track { font-size: 1.2em; -webkit-line-clamp: 3; line-clamp: 3; }

  /* A tall place gives the launch the whole width, below the cover. */
  @container speaker (aspect-ratio < 2) {
    .acts { --cover: min(100cqh - 102px, 50cqw); }
    .acts .now { grid-row: 1; grid-template-rows: minmax(0, 1fr); }
    .acts :global(.launch) { grid-column: 1 / 3; }
  }
  /* A shorter place puts the launch beside the track, and the smallest one keeps a single row. */
  @container speaker (height < 130px) {
    .board { column-gap: 8px; }
    .acts { --cover: calc(100cqh - 45px); height: calc(100% + 3px); grid-template: minmax(0, 1fr) 48px / var(--cover) minmax(0, 1fr) auto; }
    .acts .now { grid-row: 1; grid-template-rows: minmax(0, 1fr); }
    /* Words are scarce here: no empty cover, and the artist goes before the speaker's name. */
    .acts:not(:has(.cover :global(img))) .cover, .acts .artist:not(:empty) + .source { display: none; }
    .acts:not(:has(.cover :global(img))) .words { grid-column: 1 / -1; }
    .acts:not(:has(.cover :global(img))) { --cover: 0px; }
    .acts :global(.launch) { grid-area: 1 / 3; }
    .acts :global(.deck) { --key: 48px; grid-area: 2 / 1 / 3 / 4; }
  }
  @container speaker (height < 80px) or (width < 240px) {
    .acts {
      height: calc(100% + 2 * var(--pad));
      margin-block: calc(-1 * var(--pad));
      grid-template: minmax(0, 1fr) / minmax(0, 1fr) auto auto;
      column-gap: 4px;
      align-items: center;
    }
    .acts .now { grid-column: 1; grid-template-columns: minmax(0, 1fr); height: 100%; }
    .acts .cover, .acts :global(:is(.previous, .next, .mute, .slider)) { display: none; }
    .acts :global(.deck) { grid-area: 1 / 2; grid-template-columns: 48px; }
    .acts :global(.launch) { grid-area: 1 / 3; }
  }
  /* Two buttons would leave no room for a name. The sheet has the keys. */
  @container speaker (width < 140px) { .acts :global(.deck) { display: none; } }
</style>
