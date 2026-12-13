<script lang="ts">
  import { EVERYDAY_LAYOUT } from '../core/layout.ts'
  import { describe } from '../core/view-model.ts'
  import Icon from '../shell/Icon.svelte'
  import { arrange, detail, now, pickGroup, slotOrder, view } from '../shell/runtime.ts'

  let { slotId }: { slotId: string } = $props()

  // Lines that fit under the heading in each place, and in each fixed card.
  const LINES = [3, 2, 2, 4, 4, 4, 4, 4, 4, 3, 2, 3, 3]
  const FIXED_LINES: Record<string, number> = { timers: 6, lunch: 7, schedule: 2 }

  const group = $derived(slotId.slice(slotId.indexOf('.') + 1))
  const label = $derived(
    [...EVERYDAY_LAYOUT.slots, ...EVERYDAY_LAYOUT.fixed].find((slot) => slot.id === group)?.label ?? group,
  )
  const place = $derived($slotOrder.indexOf(group))
  const entries = $derived($view.byGroup[group] ?? [])
  // The first place is the large one: its first entry is set in large type.
  const lead = $derived(place === 0 ? entries[0] : undefined)
  const rest = $derived(lead ? entries.slice(1) : entries)
  const room = $derived(place >= 0 ? (LINES[place] ?? 3) : (FIXED_LINES[group] ?? 3))
  // A group with more lines than fit shows one fewer and says how many are behind the card.
  const visible = $derived(rest.length > room ? rest.slice(0, room - 1) : rest)
  const hidden = $derived(rest.length - visible.length)
  const mode = $derived(!$arrange.on ? undefined : place < 0 ? 'fixed' : $arrange.picked === group ? 'picked' : 'movable')

  function tap(): void {
    if ($arrange.on) pickGroup(group)
    else if (entries.length > 0) detail.set({ title: label, group })
  }
</script>

<button
  type="button"
  class="card group"
  class:hero={place === 0}
  data-slot={slotId}
  data-testid="group-{group}"
  data-arr={mode}
  data-count={entries.length}
  aria-pressed={mode === 'picked' ? true : undefined}
  aria-disabled={mode === 'fixed' || (!$arrange.on && entries.length === 0) ? true : undefined}
  onclick={tap}
>
  <span class="head">
    <span class="badge tint"><Icon name={group} /></span>
    <span class="title grow ell">{label}</span>
    {#if mode === 'fixed'}
      <span class="tag quiet">Stays here</span>
    {:else if mode === 'picked'}
      <span class="tag">Picked</span>
    {:else if entries.length > 1}
      <span class="muted">{entries.length}</span>
    {/if}
  </span>
  {#if lead}
    {@const reading = describe(lead, $now)}
    <span class="lead" data-testid="entry-{lead.key}" data-tone={reading.tone}>
      <span class="big ell">{reading.value}</span>
      <span class="ell">{reading.title}</span>
      {#if reading.detail}
        <span class="muted ell">{reading.detail}</span>
      {/if}
    </span>
  {/if}
  {#each visible as entry (entry.key)}
    {@const reading = describe(entry, $now)}
    <span class="reading" data-testid="entry-{entry.key}" data-tone={reading.tone}>
      <span class="grow ell">{reading.title}</span>
      <span class="val ell">{reading.value}</span>
    </span>
  {/each}
  {#if entries.length === 0}
    <span class="reading muted">Nothing reported</span>
  {:else if hidden > 0}
    <span class="reading more">{hidden} more<Icon name="next" /></span>
  {/if}
</button>
