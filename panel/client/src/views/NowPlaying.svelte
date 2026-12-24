<script lang="ts">
  import { nowPlaying } from '../core/now-playing.ts'
  import type { Entry } from '../core/view-model.ts'
  import type { Snippet } from 'svelte'
  import Icon from '../shell/Icon.svelte'
  import MusicControls from './MusicControls.svelte'
  import MusicTrack from './MusicTrack.svelte'
  import Photo from './Photo.svelte'

  // One media player's board under the detail header.
  let { entry }: { entry: Entry } = $props()
</script>

{#snippet board(shown: Entry, controls?: Snippet)}
  {@const playing = nowPlaying(shown)}
  <article class="card board" data-testid="detail-{entry.key}" data-tone={playing.tone}>
    <h2 class="ell">{shown.label}</h2>
    <div class="now" data-testid="now-playing" data-state={playing.status}>
      {#if shown.group === 'music'}
        <span class="cover" aria-hidden="true">
          <Icon name="speaker" />
          {#if shown.art}<Photo keep revision={shown.art} />{/if}
        </span>
      {/if}
      <div class="words">
        {#if playing.title}
          <p class="track">{playing.title}</p>
        {/if}
        {#if playing.artist}
          <p class="artist">{playing.artist}</p>
        {/if}
        <p class="state">{playing.state}{shown.muted ? ' · Muted' : ''}</p>
      </div>
    </div>
    {#if playing.volume}
      <p class="volume"><span class="muted">Volume</span> {playing.volume}</p>
    {/if}
    {#if controls}{@render controls()}{:else}<MusicTrack entry={shown} />{/if}
  </article>
{/snippet}

{#if import.meta.env.VITE_PANEL_CONTROLS === '1'}
  <MusicControls {entry} {board} />
{:else}
  {@render board(entry)}
{/if}

<style>
  /* One board over the rest of the detail. The whole title and artist can be read here: they wrap, and scroll if they must. */
  .board {
    display: flex;
    flex: 1;
    flex-direction: column;
    gap: 12px;
    min-width: 0;
    min-height: 0;
    padding: 16px 24px;
    overflow: hidden;
  }

  h2 {
    flex: none;
    color: var(--muted);
    font: var(--value);
    letter-spacing: -.5px;
  }

  .now {
    display: flex;
    flex: 1;
    align-items: center;
    gap: 24px;
    min-height: 0;
    overflow: hidden;
    overflow-wrap: anywhere;
  }

  .cover {
    position: relative;
    display: grid;
    flex: none;
    place-items: center;
    height: min(100%, 320px);
    aspect-ratio: 1;
    overflow: hidden;
    border-radius: var(--control);
    background: var(--high);
    color: var(--muted);
  }
  .cover :global(svg) { width: 40%; height: 40%; }
  .cover :global(img) { position: absolute; inset: 0; width: 100%; height: 100%; border-radius: 0; object-fit: cover; }

  .words { flex: 1; min-width: 0; max-height: 100%; overflow-y: auto; }

  .track {
    font: var(--headline);
    font-weight: 600;
    letter-spacing: -1px;
  }

  .artist {
    margin-top: 6px;
    color: var(--muted);
    font: var(--value);
  }

  .state { margin-top: 10px; font: var(--value); }

  /* With no track to show, the state is the board. */
  .state:only-child { margin: 0; font: var(--headline); letter-spacing: -1px; }

  .volume {
    flex: none;
    padding-top: 8px;
    border-top: 1px solid var(--line);
    font: var(--value);
    letter-spacing: -1px;
  }
  /* The slider beside it already shows the level. */
  .volume:has(~ :global(.controls)) { display: none; }

  [data-state='playing'] .state { color: var(--primary); }
  [data-state='idle'] .state { color: var(--muted); }
  [data-state='unavailable'] .state,
  [data-state='unknown'] .state {
    color: var(--muted);
    font-style: italic;
  }
  @media (max-height: 850px) {
    .board { padding: 10px 16px; gap: 8px; }
    .now { gap: 16px; }
    /* A long title leaves room for the artist and the state. */
    .track { font: var(--value); font-weight: 600; }
    /* In the Music sheet the list beside it names the speaker, in color, and artist and state share a line.
       That leaves room for a title in two lines above the keys. */
    :global(.music-sheet) h2 { position: absolute; opacity: 0; }
    :global(.music-sheet) :is(.artist, .state) { display: inline-block; margin: 0 .4em 0 0; }
  }
</style>
