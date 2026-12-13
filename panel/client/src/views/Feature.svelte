<script lang="ts">
  import { route } from '../shell/runtime.ts'

  let { slotId }: { slotId: string } = $props()
</script>

<section class="card stack" data-view={slotId} aria-label={$route.label}>
  <h1>{$route.label}</h1>
  <p class="muted">Fixture placeholder. This route is reserved for the feature and has no live data.</p>
</section>
