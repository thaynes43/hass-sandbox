<script lang="ts">
  import { posters } from '../core/posters.ts'
  import Icon from '../shell/Icon.svelte'

  let { revision }: { revision?: string } = $props()
  const { held } = posters
  const src = $derived(revision && $held.get(revision)?.src)
</script>

<!-- A picture already held draws in the same frame. Until then the slot keeps its size and says what it is. -->
<span class="print" aria-hidden="true">
  {#if src}<img class="art" {src} alt="" decoding="sync" draggable="false" />{:else}<Icon name="movies" />{/if}
</span>

<style>
  .print {
    display: grid;
    place-items: center;
    aspect-ratio: 2 / 3;
    overflow: hidden;
    border-radius: var(--inner);
    background: var(--high);
    color: var(--muted);
  }
  /* The whole poster, whatever its shape. */
  img { grid-area: 1 / 1; width: 100%; height: 100%; min-height: 0; object-fit: contain; border-radius: 0; background: #0a0a0e; }
  .print :global(svg) { width: 36%; height: auto; opacity: .5; }
</style>
