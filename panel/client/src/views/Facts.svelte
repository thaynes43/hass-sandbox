<script lang="ts">
  // The shared name and value list under a detail reading. Styled by the global .facts rules.
  let { rows, muted = true }: { rows: readonly (readonly [name: string, value: string])[]; muted?: boolean } = $props()
</script>

<dl class="facts">
  {#each rows as [name, value] (name)}
    <dt class:muted>{name}</dt>
    <dd>{value}</dd>
  {/each}
</dl>
