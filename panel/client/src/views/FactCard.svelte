<script lang="ts">
  import Facts from './Facts.svelte'
  import { attributeRows } from '../core/attribute-rows.ts'
  import { sheetReading } from '../core/sheet-words.ts'
  import type { Entry, Reading } from '../core/view-model.ts'

  // One entry's card in a detail sheet: its label, value and lines, then its attribute list.
  // The reading defaults to sheetReading(). `look` names the value's style; by default a
  // note wraps and any other value reads large.
  interface Props {
    entry: Entry
    now: number
    reading?: Pick<Reading, 'value' | 'detail' | 'tone'> & { title?: string; note?: boolean }
    look?: string
  }

  let { entry, now, reading, look }: Props = $props()

  const shown = $derived(reading ?? sheetReading(entry, now))
</script>

<article class="card fact" class:gone={entry.gone} data-testid="detail-{entry.key}" data-tone={shown.tone}>
  <h2>{entry.label}</h2>
  <p class="{look ?? (shown.note ? 'full' : 'big')}">{shown.value}</p>
  {#if shown.title !== entry.label}
    <p>{shown.title}</p>
  {/if}
  {#if shown.detail}
    <p class="muted">{shown.detail}</p>
  {/if}
  <Facts rows={attributeRows(entry, now)} />
</article>

<style>
  /* The look a view can ask for: a timer view reads its value large. */
  .read {
    font: var(--value);
    letter-spacing: -1px;
  }
</style>
