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

<span class="poster" data-title={title} aria-hidden="true" bind:this={slot}>
  {#if visible && revision}<Photo art {revision} {queue} />{/if}
</span>

<style>
  /* Both the shelf and the chosen film reserve a 2:3 slot before loading.
     Percentage padding also works on older WebViews without aspect-ratio. */
  .poster {
    display: block;
    position: relative;
    overflow: hidden;
    padding-top: 150%;
    background: var(--high);
  }
  .poster:empty::before, .poster :global(img) {
    position: absolute;
    inset: 0;
    width: 100%;
    height: 100%;
    object-fit: cover;
  }
  .poster:empty::before {
    content: attr(data-title);
    box-sizing: border-box;
    display: grid;
    place-items: center;
    text-align: center;
    padding: 8px;
    color: var(--muted);
    overflow-wrap: anywhere;
  }
</style>
