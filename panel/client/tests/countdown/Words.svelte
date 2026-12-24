<script lang="ts">
  import CountdownWords from '../../src/views/CountdownWords.svelte'

  let { row } = $props()
</script>

<CountdownWords row={$row} />
