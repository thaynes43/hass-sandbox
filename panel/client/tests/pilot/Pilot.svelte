<script lang="ts">
  import Room from '../../src/views/Room.svelte'
  import { controls, route } from './runtime.ts'
</script>

<div class="frame">
  <header class="line"><h1>Panel room pilot</h1></header>
  <main>
    {#key $route.id}
      {#if $route.kind === 'room' && $route.viewId}
        <Room slotId={$route.viewId} controls={$controls} />
      {:else}
        <div data-testid="pilot-read-only">{$route.label}</div>
      {/if}
    {/key}
  </main>
</div>
