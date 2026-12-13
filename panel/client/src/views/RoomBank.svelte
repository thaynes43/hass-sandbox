<script lang="ts">
  import { ROOM_GROUPS, describe } from '../core/view-model.ts'
  import Icon from '../shell/Icon.svelte'
  import { detail, now, view } from '../shell/runtime.ts'

  let { slotId }: { slotId: string } = $props()

  const group = $derived(slotId.slice(slotId.indexOf('.') + 1))
  const label = $derived(ROOM_GROUPS.find(([id]) => id === group)?.[1] ?? group)
  const entries = $derived($view.byGroup[group] ?? [])
</script>

<section class="bank" data-slot={slotId} data-testid="group-{group}" data-count={entries.length} aria-label={label}>
  <button type="button" class="unit bankhead" data-testid="group-{group}-detail" onclick={() => detail.set({ title: label, group })}>
    <span class="badge tint"><Icon name={group} /></span>
    <span class="title grow ell">{label}</span>
    <span class="muted">{entries.length}</span>
    <Icon name="next" />
  </button>
  {#each entries as entry (entry.key)}
    {@const reading = describe(entry, $now)}
    <button
      type="button"
      class="unit"
      data-testid="entry-{entry.key}"
      data-tone={reading.tone}
      onclick={() => detail.set({ title: entry.label, key: entry.key })}
    >
      <span class="grow two">
        <span class="ell">{reading.title}</span>
        {#if reading.detail}
          <small class="muted ell">{reading.detail}</small>
        {/if}
      </span>
      <span class="val ell">{reading.value}</span>
    </button>
  {/each}
</section>
