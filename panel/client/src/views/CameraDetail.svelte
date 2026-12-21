<script lang="ts">
  import { cameraFeedKeys, watchCameras, type CameraSelection } from '../core/camera-view.ts'
  import CameraVideo from './CameraVideo.svelte'
  import { describe, type Entry } from '../core/view-model.ts'
  import { detail } from '../shell/runtime.ts'

  let { entries, epoch, demand }: { entries: readonly Entry[]; epoch: number | null; demand: string } = $props()
  let visible = $state(!document.hidden)
  // Stable across unrelated diffs and label changes. Keep missing readings
  // in their slots, but never request a picture for one.
  const keys = $derived(visible ? demand : '')
  let selection = $state.raw<CameraSelection | null>(null)
  const selected = $derived(selection?.key ?? '')
  const feedKeys = $derived(cameraFeedKeys(keys, selection))
  let frames = $state.raw<ReadonlyMap<string, string> | null>()
  let videoEnabled = $state(false)
  let feed: ReturnType<typeof watchCameras>
  let idle: ReturnType<typeof setTimeout>

  function touch() {
    clearTimeout(idle)
    idle = setTimeout(() => detail.set(null), 120_000)
  }

  $effect(() => {
    touch()
    return () => clearTimeout(idle)
  })

  $effect(() => {
    if (!epoch || !feedKeys) return
    feed = watchCameras(
      epoch, feedKeys.split(','), () => selected, next => frames = next, enabled => videoEnabled = enabled,
    )
    return () => {
      feed.stop()
      frames = undefined
      selection = null
    }
  })
</script>

<svelte:document onvisibilitychange={() => visible = !document.hidden} />

<section class="sheets" data-selected={selected} data-testid="cameras" aria-label="Cameras" onpointerdown={touch} onfocusin={touch}>
  {#each entries.filter(e => !selected || e.key === selected) as entry (entry.key)}
    {@const url = frames?.get(entry.key)}
    {@const available = keys.split(',').includes(entry.key)}
    <article class="card stack">
      <div class="preview grow muted">
        {#if available && url}
          <img src={url} alt="" onerror={() => feed.failed(entry.key)} />
        {:else}
          {url === '' || frames === null || !available ? 'Preview unavailable' : 'Loading…'}
        {/if}
        {#if videoEnabled}
          {#if selected && frames && epoch}
            <CameraVideo cameraKey={entry.key} {epoch} />
          {/if}
        {/if}
      </div>
      <button class="row" type="button" data-testid={selected ? 'camera-back' : 'camera-' + entry.key}
        disabled={!available} onclick={() => selection = selection ? null : { key: entry.key, gridKeys: keys }}>
        <span class="grow">{entry.label}</span>
        {describe(entry, 0).value}
        {selected ? ' · All cameras' : ''}
      </button>
    </article>
  {/each}
</section>

<style>
  section {
    grid-template-rows: repeat(3, minmax(0, 1fr));
    align-items: stretch;
  }
  section:not([data-selected=""]) { grid-template: 1fr / 1fr; }
  article.card {
    position: relative;
    gap: 0;
    padding: 0;
    overflow: hidden;
    border: 1px solid var(--line);
    font: 400 clamp(14px, 1.85vh, 20px)/1.2 var(--font);
  }
  .preview {
    position: relative;
    min-height: 0;
    display: grid;
    place-items: center;
    background: var(--high);
  }
  img {
    position: absolute;
    inset: 0;
    width: 100%;
    height: 100%;
    object-fit: contain;
  }

  button {
    flex-wrap: wrap;
    gap: 0 var(--gap);
    padding: 0.35em 0.7em;
    min-height: 48px;
    overflow-wrap: anywhere;
    font-weight: 600;
    color: var(--primary);
  }
  button .grow { color: var(--ink); flex: 1 1 auto; }
  [data-selected=""] button { min-height: 0; }
  /* The grid button's hit area reaches the edges of its card. A press
     transform would make the button itself the containing block. */
  button:active:enabled { transform: none; }
  article:active { border-color: var(--primary); }
  [data-selected=""] button::after {
    content: '';
    position: absolute;
    inset: 0;
  }
  @media (max-width: 540px) {
    :global(.detail):has(> section) :global(#detail-back) {
      width: 54px;
      font-size: 0;
      padding: 0;
      gap: 0;
    }
  }
  @media (max-width: 800px) {
    section[data-selected=""] {
      grid-template: none / repeat(auto-fit, minmax(min(210px, 100%), 1fr));
      grid-auto-rows: 175px;
      overflow: auto;
    }
  }
</style>
