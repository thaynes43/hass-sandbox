<script lang="ts">
  import { createModuleSlot } from '../core/modules.ts'
  import type { ModuleLoader } from './registry.ts'
  import { goHome, noteFault, version } from './runtime.ts'

  let { slotId, label, load }: { slotId: string; label: string; load: ModuleLoader } = $props()

  // One loader and one error boundary per slot: a module that fails to load or
  // throws while rendering is replaced by a fault tile and nothing else is touched.
  const slot = createModuleSlot(() => load(), noteFault)
  const status = slot.state

  function onRenderFault(error: unknown): void {
    noteFault()
    console.error(`Panel module ${slotId} faulted`, error)
  }

  // A room that failed has no sheet that could follow the finger. A pull down still closes it.
  // A press that began before the message came is not a pull.
  let from = Infinity

  // The error stays in the console. The tile never shows raw error text.
  const retryOf = (_error: unknown, reset: () => void) => reset
</script>

{#snippet fault(retry: () => void)}
  <div class="card stack fail" role="alert" data-slot={slotId} data-state="faulted"
    onpointerdown={event => { from = event.clientY }} onpointerup={event => { if (event.clientY - from > 72) goHome() }}>
    <h2>{label} is unavailable</h2>
    <p>This part of the panel stopped. Everything else keeps working.</p>
    <div class="line">
      <button type="button" class="chip" onclick={() => { version.again(); retry() }}>Try again</button>
      {#if !slotId.startsWith('home')}<button type="button" class="chip" onclick={goHome}>Back to Home</button>{/if}
    </div>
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
  <div class="card muted" aria-busy="true" data-slot={slotId} data-state="loading">Opening {label}…</div>
{/if}
