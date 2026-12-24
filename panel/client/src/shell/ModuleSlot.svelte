<script lang="ts">
  import { onMount } from 'svelte'
  import { createModuleSlot } from '../core/modules.ts'
  import Late from './Late.svelte'
  import Lost from './Lost.svelte'
  import type { ModuleLoader } from './registry.ts'
  import { goHome, noteFault } from './runtime.ts'

  let { slotId, label, load }: { slotId: string; label: string; load: ModuleLoader } = $props()

  // One loader and one error boundary per slot: a module that fails to load or
  // throws while rendering is replaced by a fault tile and nothing else is touched.
  const slot = createModuleSlot(() => load(), noteFault)
  const status = slot.state
  onMount(() => slot.stop)

  function onRenderFault(error: unknown): void {
    noteFault()
    console.error(`Panel module ${slotId} faulted`, error)
  }

  const back = $derived(slotId.startsWith('home') ? undefined : goHome)

  // The error stays in the console. The tile never shows raw error text.
  const retryOf = (_error: unknown, reset: () => void) => reset
</script>

{#if $status.status === 'ready'}
  {@const View = $status.module.default}
  <svelte:boundary onerror={onRenderFault}>
    <View {slotId} />
    {#snippet failed(error, reset)}
      <Lost {label} lost={false} retry={retryOf(error, reset)} to="Home" {back} {slotId} />
    {/snippet}
  </svelte:boundary>
{:else if $status.status === 'faulted'}
  <Lost {label} lost={true} retry={slot.retry} to="Home" {back} {slotId} />
{:else if back}
  <Late title={label} close={back} {slotId} />
{:else}
  <div class="card muted wait" aria-busy="true" data-slot={slotId} data-state="loading">Opening {label}…</div>
{/if}
