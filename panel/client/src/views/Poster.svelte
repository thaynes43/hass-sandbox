<script lang="ts">
  import type { PosterQueue } from '../core/movie-posters.ts'
  import Photo from './Photo.svelte'

  let { revision, title, queue }: { revision?: string; title: string; queue: PosterQueue } = $props()
  let slot: globalThis.HTMLSpanElement
  let visible = $state.raw(false)

  // The poster slot keeps its size while the image loads. Both the horizontal
  // shelf and the vertical sheet clip it. Photo owns cancellation and cleanup.
  $effect(() => {
    if (!revision) return
    const observer = new globalThis.IntersectionObserver(entries => {
      const last = entries[entries.length - 1]
      visible = last.isIntersecting && last.intersectionRatio >= 0.8
    }, { threshold: 0.8 })
    observer.observe(slot)
    return () => observer.disconnect()
  })
</script>

<span class="poster" data-letter={title.slice(0, 1)} aria-hidden="true" bind:this={slot}>
  {#if visible && revision}<Photo art {revision} {queue} />{/if}
</span>

<style>
  /* Explicit height reserves a 2:3 print even on WebViews without aspect-ratio. */
  .poster {
    --height: var(--poster-height, clamp(120px, 20.5vh, 230px));
    display: grid;
    grid-template: minmax(0, 1fr) / minmax(0, 1fr);
    place-items: center;
    flex: none;
    width: min(100%, calc(var(--height) * 2 / 3));
    height: var(--height);
    margin: 0 auto 7px;
    background: var(--high);
    border-radius: 9px;
    color: var(--primary);
    overflow: hidden;
  }
  .poster:empty::before { content: attr(data-letter); font-size: 2.3em; font-weight: 500; }
  .poster :global(img) { display: block; height: 100%; width: 100%; object-fit: contain; }
</style>
