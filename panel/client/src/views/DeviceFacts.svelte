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
  <section class="card stack" data-testid="facts-{entry.key}"><p>Details</p><Facts {rows} /></section>
{/if}
