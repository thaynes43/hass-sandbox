<script lang="ts">
  import type { Entry } from '../core/view-model.ts'
  import Icon from '../shell/Icon.svelte'
  import { detail } from '../shell/runtime.ts'
  import DeviceTile from './DeviceTile.svelte'
  import History from './History.svelte'
  import type { DeviceControls } from '../core/device-controls.ts'

  import type { RoomSection } from '../core/room-order.ts'
  import type { Bank } from '../core/room-plan.ts'
  import type { Preset } from '../core/room-sections.ts'

  /** `plan` is how the room lays one of its sections out. */
  let { plan, controls, presets }: {
    plan: Bank<RoomSection<Entry>>; controls?: DeviceControls; presets?: ReadonlyMap<string, readonly Preset[]>
  } = $props()
  const { id: group, label, entries } = $derived(plan.section)
  const open = () => detail.set({ title: label, keys: entries.map(entry => entry.key) })
</script>

<section class="cluster" class:headed={plan.headed} style:--cols={plan.cols} data-slot="room.{group}" data-testid="group-{group}"
  data-count={entries.length} aria-label={label}>
  {#if plan.headed}
    <button type="button" class="section-name" data-testid="group-{group}-detail" onclick={open}>
      {label}<Icon name="next" />
    </button>
  {/if}
  {#each entries as entry, index (entry.key)}
    {#if entry.power}
      <div class="power-graph" style:grid-row="span {plan.spans[index]}"><DeviceTile {entry} span={plan.spans[index]} /><History {entry} plain /></div>
    {:else}
      <DeviceTile {entry} {controls} iconSwitch={entry.raw?.iconSwitch === true} presets={presets?.get(entry.key)} span={plan.spans[index]} />
    {/if}
  {/each}
</section>

<style>
  .cluster {
    display: grid;
    grid-template-columns: repeat(var(--cols), minmax(0, 1fr));
    grid-auto-rows: minmax(var(--snap-step), auto);
    column-gap: 10px;
    min-width: 0;
  }
  /* The tile's own words in the upper row, and the line over the rest of it, so it is positioned like the tile. A touch anywhere is the tile's. */
  .power-graph { display: grid; min-width: 0; }
  .power-graph > :global(*) { grid-area: 1 / 1; }
  .power-graph :global(.whole) { padding-bottom: var(--snap-step); }
  .power-graph > :global(.plain) { position: relative; align-self: end; height: calc(var(--snap-step) - 4px); margin-bottom: 4px; overflow: hidden; border-radius: 0 0 17px 17px; font: var(--detail); text-indent: 16px; pointer-events: none; }
  .power-graph > :global(.plain svg) { height: 100%; }
  .headed { grid-template-rows: var(--head); }
  .section-name {
    display: flex;
    align-items: center;
    grid-column: 1 / -1;
    justify-content: flex-start;
    align-self: end;
    justify-self: start;
    min-height: 48px;
    padding: 0 8px 0 0;
    border-radius: var(--inner);
    gap: 6px;
    font: 500 clamp(17px,1.2vw,22px)/24px var(--font);
    color: var(--muted);
  }
  .section-name :global(svg) { width: 18px; height: 18px; }
</style>
