<script lang="ts">
  import Photo from './Photo.svelte'

  let { revision }: { revision: string } = $props()
  let slot: globalThis.HTMLSpanElement
  let visible = $state.raw(false)

  // The poster slot keeps its size while the image loads. Both the horizontal
  // shelf and the vertical sheet clip it. Photo owns cancellation and cleanup.
  $effect(() => {
    const observer = new globalThis.IntersectionObserver(entries => {
      const last = entries[entries.length - 1]
      visible = last.isIntersecting && last.intersectionRatio >= 0.42
    }, { threshold: 0.42 })
    observer.observe(slot)
    return () => observer.disconnect()
  })
</script>

<span class="poster" bind:this={slot}>
  {#if visible}<Photo art {revision} />{/if}
</span>

<style>
  .poster {
    display: block;
    width: 100%;
    max-height: clamp(165px, 53vh - 183px, 400px);
    background: var(--high);
    border-radius: 10px;
    aspect-ratio: 2/3;
    margin-bottom: 8px;
  }
  .poster :global(img) { display: block; height: 100%; object-fit: contain; }
</style>
