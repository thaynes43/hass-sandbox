<script lang="ts">
  // The shared name and value list under a detail reading. Styled by the global .facts rules.
  let { rows, muted = true }: { rows: readonly (readonly string[])[]; muted?: boolean } = $props()
</script>

<dl class="facts">
  {#each rows as row (row[0])}
    <dt class:muted>{row[0]}</dt>
    <dd>{row[1]}</dd>
  {/each}
</dl>
