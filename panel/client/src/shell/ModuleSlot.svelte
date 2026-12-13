<script lang="ts">
  import { createModuleSlot } from '../core/modules.ts'
  import type { ModuleLoader } from './registry.ts'
  import { noteFault } from './runtime.ts'

  let { slotId, label, load }: { slotId: string; label: string; load: ModuleLoader } = $props()

  // One loader and one error boundary per slot: a module that fails to load or
  // throws while rendering is replaced by a fault tile and nothing else is touched.
  const slot = createModuleSlot(() => load(), noteFault)
  const status = slot.state

  function onRenderFault(error: unknown): void {
    noteFault()
    console.error(`Panel module ${slotId} faulted`, error)
  }

  // The error stays in the console. The tile never shows raw error text.
  const retryOf = (_error: unknown, reset: () => void) => reset
</script>

{#snippet fault(retry: () => void)}
  <div class="card stack fail" role="alert" data-slot={slotId} data-state="faulted">
    <h2>{label} is unavailable</h2>
    <p>This part of the panel stopped. Everything else keeps working.</p>
    <button type="button" class="chip" onclick={retry}>Try again</button>
  </div>
{/snippet}

{#if $status.status === 'ready'}
  {@const View = $status.module.default}
  <svelte:boundary onerror={onRenderFault}>
    <View {slotId} />
    {#snippet failed(error, reset)}
      {@render fault(retryOf(error, reset))}
    {/snippet}
  </svelte:boundary>
{:else if $status.status === 'faulted'}
  {@render fault(slot.retry)}
{:else}
  <div class="card muted" aria-busy="true" data-slot={slotId} data-state="loading">{label}</div>
{/if}
