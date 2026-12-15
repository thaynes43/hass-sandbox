<script lang="ts">
  import BoardFrame from './BoardFrame.svelte'
  import Facts from './Facts.svelte'
  import { attributeRows, describe, type Entry, type Reading } from '../core/view-model.ts'

  // One entry's card in a detail sheet: its label, value and lines, then its attribute list.
  // The reading defaults to describe(). `look` names the value's style; by default a
  // note wraps and any other value reads large. A view that words its own line passes
  // `said`, shown in place of the title line and only when it has text.
  interface Props {
    entry: Entry
    now: number
    reading?: Pick<Reading, 'value' | 'detail' | 'tone'> & { title?: string; note?: boolean }
    look?: string
    said?: string | null
  }

  let { entry, now, reading, look, said }: Props = $props()

  const shown = $derived(reading ?? describe(entry, now))
</script>

<article class="card fact" data-testid="detail-{entry.key}" data-tone={shown.tone}>
  <h2>{entry.label}</h2>
  {#if entry.boardFrame}
    <BoardFrame frame={entry.boardFrame} />
  {/if}
  <p class={look ?? (shown.note ? 'full' : 'big')}>{shown.value}</p>
  {#if said !== undefined}
    {#if said}
      <p class="said">{said}</p>
    {/if}
  {:else if shown.title !== entry.label}
    <p>{shown.title}</p>
  {/if}
  {#if shown.detail}
    <p class="muted">{shown.detail}</p>
  {/if}
  <Facts rows={attributeRows(entry, now)} />
</article>

<style>
  /* The looks a view can ask for. Weather words its line in body text; a timer view reads its value large. */
  .said {
    font: var(--body);
    letter-spacing: 0;
  }

  .read {
    font: var(--value);
    letter-spacing: -1px;
  }
</style>
