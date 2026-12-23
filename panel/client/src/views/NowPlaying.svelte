<script lang="ts">
  import { nowPlaying } from '../core/now-playing.ts'
  import type { Entry } from '../core/view-model.ts'
  import type { Snippet } from 'svelte'
  import { route } from '../shell/runtime.ts'
  import DeviceActions from './DeviceActions.svelte'
  import MusicControls from './MusicControls.svelte'

  // One media player's board under the detail header.
  let { entry }: { entry: Entry } = $props()
</script>

{#snippet board(shown: Entry, controls?: Snippet)}
  {@const playing = nowPlaying(shown)}
  <article class="card board" data-testid="detail-{entry.key}" data-tone={playing.tone}>
    <h2 class="ell">{shown.label}</h2>
    <div class="now" data-testid="now-playing" data-state={playing.status}>
      <p class="state ell">{playing.state}</p>
      {#if playing.title}
        <p class="track clamp2">{playing.title}</p>
      {/if}
      {#if playing.artist}
        <p class="artist ell">{playing.artist}</p>
      {/if}
    </div>
    {#if playing.volume}
      <p class="volume"><span class="muted">Volume</span> {playing.volume}</p>
    {/if}
    {#if controls}{@render controls()}{/if}
  </article>
{/snippet}

{#if import.meta.env.VITE_PANEL_CONTROLS === '1'}
  {#if $route.kind === 'home'}
    <MusicControls {entry} {board} />
  {:else}
    {#snippet roomActions()}<DeviceActions {entry} />{/snippet}
    {@render board(entry, roomActions)}
  {/if}
{:else}
  {@render board(entry)}
{/if}

<style>
  /* One board over the rest of the detail. Nothing scrolls: text that does not fit is cut. Colors come from the role tokens. */
  .board {
    display: flex;
    flex: 1;
    flex-direction: column;
    gap: 8px;
    padding: 16px 24px;
    overflow: hidden;
  }

  h2 {
    flex: none;
    color: var(--muted);
    font: var(--value);
    letter-spacing: -1px;
  }

  .now {
    display: flex;
    flex: 1;
    flex-direction: column;
    justify-content: center;
    gap: 6px;
    min-height: 0;
    overflow: hidden;
    overflow-wrap: anywhere;
  }

  .state {
    flex: none;
    font: var(--headline);
    letter-spacing: -1.5px;
  }

  /* With no track to show, the state is the board. */
  .state:last-child {
    font: var(--display);
    letter-spacing: -3px;
  }

  .board .track {
    overflow: hidden;
    -webkit-line-clamp: 2;
    line-clamp: 2;
  }

  .board .artist, .board h2 {
    overflow: hidden;
    white-space: nowrap;
    text-overflow: ellipsis;
  }

  .track {
    flex: none;
    font: var(--display);
    letter-spacing: -3px;
  }

  .artist {
    flex: none;
    color: var(--muted);
    font: var(--headline);
    letter-spacing: -1.5px;
  }

  .volume {
    flex: none;
    padding-top: 8px;
    border-top: 1px solid var(--line);
    font: var(--value);
    letter-spacing: -1px;
  }

  [data-state='playing'] > .state {
    color: var(--primary);
  }

  [data-state='idle'] > .state {
    color: var(--muted);
  }

  [data-state='unavailable'] > .state,
  [data-state='unknown'] > .state {
    color: var(--muted);
    font-style: italic;
  }
  @media (max-height: 850px) {
    .board { padding: 12px 20px; gap: 6px; }
    .board h2, .board .volume, .board .artist, .board .state {
      font-size: 24px;
      line-height: 30px;
      letter-spacing: -.5px;
    }
    .board .track, .board .state:last-child {
      font-size: 34px;
      line-height: 40px;
      letter-spacing: -1px;
    }
  }
</style>
