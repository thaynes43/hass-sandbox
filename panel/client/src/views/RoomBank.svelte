<script lang="ts">
  import { describe, type Entry } from '../core/view-model.ts'
  import Icon from '../shell/Icon.svelte'
  import { detail, now } from '../shell/runtime.ts'
  import DeviceTile from './DeviceTile.svelte'
  import { tileHold } from './room-gestures.ts'
  import type { DeviceControls } from '../core/device-controls.ts'

  import type { RoomSection } from '../core/room-order.ts'
  import { isModel, type Model } from '../core/protocol.ts'

  let { section, curated, controls, model }: {
    section: RoomSection<Entry>; curated: boolean; controls?: DeviceControls; model?: Model | null
  } = $props()
  /** Read from the message itself: only a room has these fields, so Home's parser leaves them alone. */
  const wire = (entry: Entry) => {
    const raw = model?.[entry.key]
    return isModel(raw) ? raw : {}
  }
  const { id: group, label, entries } = $derived(section)
  const open = () => detail.set({ title: label, keys: entries.map(entry => entry.key) })
  const hold = tileHold()
  $effect(() => hold.stop)
</script>

<section class:bank={!curated} class:cluster={curated} data-slot="room.{group}" data-testid="group-{group}"
  data-count={entries.length} aria-label={label}>
  {#if curated}
    <button type="button" class="section-name" data-testid="group-{group}-detail" onclick={open}>
      {label}<Icon name="next" />
    </button>
    {#each entries as entry (entry.key)}
      <DeviceTile {entry} {controls} iconSwitch={wire(entry).iconSwitch === true} />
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
  .cluster {
    display: grid;
    grid-template-columns: repeat(2,minmax(0,1fr));
    grid-auto-rows: minmax(var(--snap-step),auto);
    column-gap: 10px;
    align-items: stretch;
    min-width: 0;
  }
  /* The reference grids keep their column count as items are hidden. */
  .cluster:only-child, .cluster[data-slot='room.overview'],
  :global(.room[data-room='shed']) .cluster {
    grid-column: 1 / -1;
  }
  :global(.room:is([data-room='kitchen-dining'], [data-room='living-room'])) .cluster[data-slot='room.overview'] {
    grid-column: 1 / -1;
    grid-template-columns: repeat(4,minmax(0,1fr));
  }
  :global(.room:is([data-room='primary'], [data-room='bed-bath-beyond'])) .cluster[data-slot='room.overview'],
  :global(.room[data-room='living-room']) .cluster:not([data-slot='room.overview']) {
    grid-column: 1 / -1;
    grid-template-columns: repeat(3,minmax(0,1fr));
  }
  .section-name {
    display: flex;
    align-items: center;
    grid-column: 1 / -1;
    justify-content: flex-start;
    align-self: end;
    min-height: 48px;
    padding: 0;
    gap: 6px;
    font: 500 clamp(17px,1.2vw,22px)/24px var(--font);
    color: var(--muted);
  }
  .section-name :global(svg) { width: 18px; height: 18px; }
  @media (min-width: 1150px) {
    :global(.banks.three) .cluster {
      grid-template-columns: minmax(0, 1fr);
    }
  }
  .cluster { grid-template-rows: var(--snap-step); }
</style>
