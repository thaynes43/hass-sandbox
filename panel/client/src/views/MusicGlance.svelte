<script lang="ts">
  import Icon from '../shell/Icon.svelte'
  import { nowPlaying } from '../core/now-playing.ts'
  import type { Entry } from '../core/view-model.ts'

  // The whole Home card opens detail. These are readings, never playback controls: a granted
  // display's Play or Pause lies beside the card, over the space `control` keeps free.
  let { entry, others = 0, control = false, note = '' }: { entry: Entry; others?: number; control?: boolean; note?: string } = $props()
  const playing = $derived(nowPlaying(entry))
</script>

<span class="music" class:control data-testid="music-glance" data-state={playing.status} data-tone={playing.tone}>
  <span class="speaker" aria-hidden="true">
    <Icon name="speaker" />
  </span>
  <span class="words">
    <span class="source">
      <span class="ell">{entry.label}</span>
      {#if others}<span class="others">+{others}</span>{/if}
      {#if playing.title}<span class="status">{playing.state}</span>{/if}
    </span>
    {#if note}<span class="refusal ell">{note}</span>{/if}
    <span class="track ell">{playing.title || playing.state}</span>
    {#if playing.artist}<span class="artist ell">{playing.artist}</span>{/if}
  </span>
  <span class="edge">
    <span class="details" aria-hidden="true">Details <span>›</span></span>
    {#if playing.volume}
      <span class="volume" data-testid="music-volume">
        <span>Vol. {playing.volume}</span>
        <span class="level" aria-hidden="true" data-width={parseInt(playing.volume)}></span>
      </span>
    {/if}
  </span>
</span>

<style>
  .music {
    display: grid;
    grid-template-rows: minmax(0, 1fr);
    grid-template-columns: clamp(30px, 3.8vh, 42px) minmax(0, 1fr) auto;
    align-items: center;
    gap: clamp(9px, 0.8vw, 15px);
    flex: 1;
    min-height: 0;
    width: 100%;
    overflow: hidden;
    text-align: left;
  }
  .control { padding-right: 68px; }
  .speaker {
    display: grid;
    place-items: center;
    color: var(--muted);
    padding: 5px;
    border-radius: 10px;
    background: color-mix(in srgb, var(--primary) 9%, transparent);
  }
  .speaker :global(svg) { width: 100%; height: auto; max-height: 46px; }
  [data-state='playing'] .speaker { color: var(--primary); }
  .words { display: flex; flex-direction: column; gap: 2px; min-width: 0; min-height: 0; max-height: 100%; overflow-y: auto; overscroll-behavior: contain; }
  .words > span { flex: none; }
  .source { display: flex; gap: 7px; min-width: 0; color: var(--muted); font-size: 0.76em; line-height: 1.2; }
  .others { flex: none; }
  .track { color: var(--ink); font-size: 1.15em; font-weight: 550; line-height: 1.18; letter-spacing: -0.02em; }
  .artist { color: var(--muted); font-size: 0.82em; line-height: 1.2; }
  .words > .refusal { color: var(--on-error); font-size: 0.76em; line-height: 1.2; }
  .status { flex: none; color: var(--primary); }
  [data-tone='na'] .track { color: var(--muted); font-weight: 450; }
  .edge { display: flex; flex-direction: column; align-items: flex-end; justify-content: center; gap: 10px; }
  .details { display: flex; align-items: center; gap: 6px; color: var(--muted); font-size: 0.7em; line-height: 1; }
  .details > span { color: var(--ink); font-size: 1.7em; line-height: 0.7; }
  .volume { display: flex; flex-direction: column; gap: 5px; width: clamp(47px, 4.7vw, 75px); color: var(--muted); font-size: 0.72em; line-height: 1.1; text-align: right; }
  @media (max-height: 850px) {
    .music { gap: 8px; }
    .words { gap: 1px; }
    .track { font-size: 1.05em; }
    .source { font-size: 0.72em; }
    .artist { font-size: 0.76em; }
    .edge { gap: 8px; }
    .speaker { padding: 3px; }
  }
</style>
