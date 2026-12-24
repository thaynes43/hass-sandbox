<script lang="ts">
  import { describe, type Entry } from '../core/view-model.ts'
  import Icon from '../shell/Icon.svelte'
  import { detail, now } from '../shell/runtime.ts'
  import DeviceTile from './DeviceTile.svelte'
  import History from './History.svelte'
  import { tileHold } from './room-gestures.ts'
  import type { DeviceControls } from '../core/device-controls.ts'

  import type { RoomSection } from '../core/room-order.ts'
  import type { Bank } from '../core/room-plan.ts'
  import type { Preset } from '../core/room-sections.ts'

  let { section, plan, controls, presets }: {
    section: RoomSection<Entry>; controls?: DeviceControls
    /** How the room lays this section out. A room without curated cards has no plan. */
    plan?: Bank<RoomSection<Entry>>; presets?: ReadonlyMap<string, readonly Preset[]>
  } = $props()
  const { id: group, label, entries } = $derived(section)
  const open = () => detail.set({ title: label, keys: entries.map(entry => entry.key) })
  const hold = tileHold()
  $effect(() => hold.stop)
</script>

<section class:bank={!plan} class:cluster={plan} class:headed={plan?.headed} style:--cols={plan?.cols} data-slot="room.{group}" data-testid="group-{group}"
  data-count={entries.length} aria-label={label}>
  {#if plan}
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
  {:else}
    <button type="button" class="unit bankhead" data-testid="group-{group}-detail" onclick={open}>
      <span class="badge tint"><Icon name={group} /></span>
      <span class="title grow ell">{label}</span>
      <span class="muted">{entries.length}</span>
      <Icon name="next" />
    </button>
    {#each entries as entry (entry.key)}
      {#if controls?.power(entry) || (entry.kind === 'scene' && controls?.has(entry))}
        <DeviceTile {entry} {controls} />
      {:else}
        {@const reading = describe(entry, $now)}
        {@const show = () => detail.set({ title: entry.label, key: entry.key })}
        <button
          type="button"
          class="unit"
          class:gone={entry.gone}
          data-testid="entry-{entry.key}"
          data-tone={reading.tone}
          onpointerdown={event => hold.down(event, show)}
          onpointermove={hold.move}
          onpointerup={hold.stop}
          onpointercancel={hold.stop}
          oncontextmenu={event => hold.menu(event, show)}
          onclick={show}
        >
          <span class="grow two">
            <span class="ell">{reading.title}</span>
            {#if reading.detail}
              <small class="muted ell">{reading.detail}</small>
            {/if}
          </span>
          <span class="val ell">{reading.value}</span>
        </button>
      {/if}
    {/each}
  {/if}
</section>

<style>
  .two { display: flex; flex-direction: column; }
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
  /* A plain list has no planned rows: two of its 32px lines, and words that follow the screen. */
  .bank :global(.device-tile) { --snap-step: 64px; --name: clamp(15px, 1vw, 19px); --value: clamp(14px, .9vw, 17px); }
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
