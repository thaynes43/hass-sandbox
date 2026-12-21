<script lang="ts">
  import { describe, type Entry } from '../core/view-model.ts'
  import Icon from '../shell/Icon.svelte'
  import { detail, now } from '../shell/runtime.ts'

  import type { RoomSection } from '../core/room-order.ts'

  let { section, curated }: { section: RoomSection<Entry>; curated: boolean } = $props()
  const { id: group, label, entries } = $derived(section)
  const open = () => detail.set({ title: label, keys: entries.map(entry => entry.key) })
</script>

<section class:bank={!curated} class:cluster={curated} data-slot="room.{group}" data-testid="group-{group}"
  data-count={entries.length} aria-label={label}>
  {#if curated}
    <button type="button" class="section-name" data-testid="group-{group}-detail" onclick={open}>
      {label}<Icon name="next" />
    </button>
    {#each entries as entry (entry.key)}
      {@const reading = describe(entry, $now)}
      <button type="button" class="tile" data-testid="entry-{entry.key}" data-tone={reading.tone}
        class:lit={entry.group === 'lights' && entry.state === 'on'}
        onclick={() => detail.set({ title: entry.label, key: entry.key })}>
        <span class="symbol"><Icon name={entry.group} /></span>
        <span class="caption">{entry.label}<span class="val">{reading.glance || reading.value}{#if reading.detail && ['light', 'fan', 'cover'].includes(entry.kind)}{' · ' + reading.detail}{/if}</span></span>
      </button>
    {/each}
  {:else}
    <button type="button" class="unit bankhead" data-testid="group-{group}-detail" onclick={open}>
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
  .cluster { grid-template-rows: var(--snap-step); }
  :global([data-palette='glass']) .tile {
    background-image: linear-gradient(145deg, #fff1, transparent 46%, #97deed0b);
    box-shadow: inset 0 1px #fff3, inset 0 0 0 1px #b8dbff26;
  }
  .tile {
    display: flex;
    align-items: center;
    --accent: var(--primary);
    min-width: 0;
    min-height: calc(var(--snap-step) - 8px);
    margin-block: 4px;
    justify-content: flex-start;
    padding: var(--tile-pad) clamp(8px, .7vw, 14px);
    gap: clamp(8px, .65vw, 14px);
    background: var(--surface);
    border-radius: var(--card);
    font: 500 clamp(16px,1vw,19px)/var(--room-line) var(--font);
    text-align: left;
  }
  .tile.lit { --accent: light-dark(#915107, #ffd38a); }
  .tile:is([data-tone='on'], .lit) { background-color: color-mix(in srgb, var(--accent) 11%, var(--surface)); }
  .symbol {
    width: clamp(34px, 2.1vw, 42px);
    aspect-ratio: 1;
    flex: none;
    display: grid;
    place-items: center;
    color: var(--muted);
    background: color-mix(in srgb, currentColor 10%, transparent);
    border-radius: 50%;
  }
  .symbol :global(svg) { width: 60%; height: 60%; }
  .caption { flex: 1; min-width: 0; overflow-wrap: anywhere; }
  .tile .val { display: block; max-width: none; color: var(--muted); font: 400 clamp(15px, .92vw, 18px)/var(--room-line) var(--font); }
  .tile:is([data-tone='on'], .lit) :is(.symbol, .val) { color: var(--accent); }
  .tile[data-tone='na'] .symbol { opacity: 0.68; }
</style>
