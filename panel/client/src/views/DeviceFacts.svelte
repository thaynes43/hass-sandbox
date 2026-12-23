<script lang="ts">
  import { attributeRows } from '../core/attribute-rows.ts'
  import type { Entry } from '../core/view-model.ts'
  import { now } from '../shell/runtime.ts'
  import Facts from './Facts.svelte'

  // Everything the device reports beside its state, at the end of its sheet.
  let { entry }: { entry: Entry } = $props()
  const rows = $derived(attributeRows(entry, $now))
</script>

{#if rows.length}
  <section aria-label="Details" data-testid="facts-{entry.key}">
    <h2>Details</h2>
    <Facts {rows} />
  </section>
{/if}

<style>
  section { margin: 12px; padding: 18px 22px; border-radius: var(--radius); background: var(--surface); font: 400 18px/24px var(--font); }
  h2 { margin-bottom: 10px; font: 500 20px/26px var(--font); }
</style>
