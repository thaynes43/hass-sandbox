<script lang="ts">
  // The Board's display, read only: 132 cells in row order. A character is shown as written, and a to h is a colour.
  let { frame }: { frame: string } = $props()
</script>

<span class="vb" data-testid="board-frame">
  {#each frame as cell, at (at)}
    <span data-color={cell > 'Z' ? cell : undefined}>{cell > 'Z' ? '' : cell}</span>
  {/each}
</span>
