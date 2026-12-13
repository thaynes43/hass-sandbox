<script lang="ts">
  import { faultDrill } from '../shell/runtime.ts'

  let { slotId }: { slotId: string } = $props()

  // Seeded failure for the fault-isolation check: throws while rendering.
  function explode(): string {
    throw new Error('seeded module fault')
  }
</script>

<div class="card stack" data-slot={slotId} data-testid="fault-drill">
  <h2>Fault drill</h2>
  <p class="muted">{$faultDrill ? explode() : 'This module is healthy.'}</p>
</div>
