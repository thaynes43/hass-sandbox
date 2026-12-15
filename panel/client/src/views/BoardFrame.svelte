<script lang="ts">
  // The Board's display, read only: 132 cells in row order. A character is shown as written, and a to h is a colour.
  let { frame }: { frame: string } = $props()
  const colors = ['red', 'orange', 'yellow', 'green', 'blue', 'violet', 'white', 'black']
  // Separate rows before speaking them so words never run together at a line break.
  const description = $derived(frame.match(/.{22}/g)?.join(' ').replace(/([a-h])\1*/g, (_, code: string) => ' ' + colors[code.charCodeAt(0) - 97] + ' ').trim() || 'Blank board')
</script>

<span class="vb" data-testid="board-frame" role="img" aria-label={description}>
  {#each frame as cell, at (at)}
    <span data-color={cell > 'Z' ? cell : undefined}>{cell > 'Z' ? '' : cell}</span>
  {/each}
</span>
