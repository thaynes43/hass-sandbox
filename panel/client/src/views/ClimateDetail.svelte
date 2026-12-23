<script lang="ts">
  import { onMount, tick } from 'svelte'
  import { NOT_REPORTED, comfortView, groupReadings, sensorReading, type Zone } from '../core/comfort-view.ts'
  import { type Entry } from '../core/view-model.ts'
  import { connectClimate } from '../core/climate-connection.ts'
  import { matches, type ClimateState } from '../core/climate-range.ts'
  import ClimateModes from './ClimateModes.svelte'
  import ClimateRange from './ClimateRange.svelte'
  import Icon from '../shell/Icon.svelte'
  import FactCard from './FactCard.svelte'
  import Facts from './Facts.svelte'
  import DeviceActions from './DeviceActions.svelte'

  // Readings remain independent of the optional device controls. `stale` marks held values while the link is down.
  let { entries, now, stale }: { entries: readonly Entry[]; now: number; stale?: boolean } = $props()

  const comfort = $derived(comfortView(entries, now))
  let climate = $state.raw<ClimateState>({ zones: [], ready: false })
  let link = $state.raw<ReturnType<typeof connectClimate>>()
  const floors = $derived(groupReadings(comfort, climate.zones))

  onMount(() => {
    if (import.meta.env.VITE_PANEL_CONTROLS !== '1' || stale) return
    link = connectClimate(next => climate = next)
    return link.close
  })

  // The reading on view, with how far the list was scrolled. It is looked up live, so a change or a removal shows here too.
  let opened: { key: string; top: number } | null = $state.raw(null)
  const zone = $derived(comfort.zones.find(({ entry }) => entry.key === opened?.key))
  const sensor = $derived(comfort.others.find(({ key }) => key === opened?.key))

  const find = (id: string) => document.querySelector<globalThis.HTMLElement>(`[data-testid="${id}"]`)

  function open(key: string): void {
    opened = { key, top: find('climate-detail')?.scrollTop ?? 0 }
    void tick().then(() => find('climate-back')?.focus({ preventScroll: true }))
  }

  /** Back to the same place in the list and the button that opened the reading, when it is still listed. */
  function back(): void {
    const from = opened
    if (!from) return
    opened = null
    void tick().then(() => {
      const list = find('climate-detail')
      if (list) list.scrollTop = from.top
      ;(find(`open-${from.key}`) ?? document.getElementById('detail-back'))?.focus({ preventScroll: true })
    })
  }

  // Escape steps back to the list. The shell closes the whole sheet only for a key nobody took,
  // and a key pressed in another layer, such as the theme picker, is not taken here.
  function onkeydown(event: globalThis.KeyboardEvent): void {
    if (event.key !== 'Escape' || event.repeat || event.defaultPrevented || !opened) return
    if (event.target !== document.body && !find('climate-reading')?.contains(event.target as globalThis.Node)) return
    event.preventDefault()
    back()
  }
</script>

<svelte:document {onkeydown} />

{#snippet readings(zone: Zone)}
  {@const floor = climate.zones.find(row => row.key === zone.entry.key)}
  {@const range = floor?.range}
  {@const modes = link && link.allowed(zone.entry) && floor?.modes && matches(zone.entry, floor.modes) ? floor.modes : undefined}
  {@const enabled = climate.ready && !climate.adjusting?.includes(zone.entry.key)}
  {#if zone.live}
    <div class="temps">
      {#each zone.temps as [name, value] (name)}
        <p class="temp">
          <span class="muted">{name}</span>
          <span class={value ? 'num' : 'none'}>{value ?? NOT_REPORTED}</span>
        </p>
      {/each}
      {#if import.meta.env.VITE_PANEL_CONTROLS === '1' && !stale}
        {#if link && link.allowed(zone.entry) && range && matches(zone.entry, range)}
          <ClimateRange entry={zone.entry} {range} {enabled} step={link.step} />
        {:else if climate.ready && (zone.entry.state === 'heat' || zone.entry.state === 'cool')}
          <DeviceActions entry={zone.entry} />
        {/if}
      {/if}
    </div>
    {#if import.meta.env.VITE_PANEL_CONTROLS === '1' && !stale}
      {#if link && modes}
        <ClimateModes entry={zone.entry} {modes} {enabled} setMode={link.setMode} />
      {/if}
      {#if climate.pending === zone.entry.key}<p class="muted" role="status">Waiting for thermostat…</p>{/if}
    {/if}
  {:else}
    <p class="big">{zone.mode}</p>
  {/if}
  <dl class="facts status">
    <!-- The pressed button already says the mode. -->
    {#each modes && !stale ? zone.status.slice(1) : zone.status as [name, value] (name)}
      <dt class="muted">{name}</dt>
      <dd class:warm={value === 'Heating'} class:cool={value === 'Cooling'}>{value}</dd>
    {/each}
  </dl>
{/snippet}

{#snippet tiles(items: readonly Entry[], floor?: string)}
  <div class="tiles">
    {#each items as entry (entry.key)}
      {@const reading = sensorReading(entry, now)}
      <button type="button" class="card tile" data-testid="open-{entry.key}" data-tone={reading.tone} onclick={() => open(entry.key)}>
        <!-- Below its floor a sensor needs no floor name, and "Occupied" needs no "Occupancy". -->
        <span class="muted">{floor ? entry.label.replace(floor + ' ', '').replace(/( Sensor)? Occupancy$/, '') : entry.label}</span>
        <span class="tile-value">{reading.value}</span>
      </button>
    {/each}
  </div>
{/snippet}

{#if climate.note && !stale}<p class="muted" role="status">{climate.note}</p>{/if}

{#if opened}
  <div class="comfort" data-testid="climate-reading">
    <div class="line">
      <button type="button" class="chip" data-testid="climate-back" onclick={back}><Icon name="back" />Back to climate</button>
    </div>
    {#if stale}
      <p class="muted" role="status">Last known reading. It may be out of date.</p>
    {/if}
    {#if zone}
      <article class="card fact" data-testid="detail-{zone.entry.key}" data-tone={zone.tone} class:warm={zone.status[1][1] === 'Heating'} class:cool={zone.status[1][1] === 'Cooling'}>
        <h2>{zone.entry.label}</h2>
        {@render readings(zone)}
        <Facts rows={zone.gap ? [['Compared with target', zone.gap], ...zone.rows] : zone.rows} />
      </article>
    {:else if sensor}
      <FactCard entry={sensor} {now} reading={sensorReading(sensor, now)} />
    {:else}
      <p class="card muted" role="status">This reading is no longer reported.</p>
    {/if}
    {#if zone || sensor}
      <p class="muted">Latest reading only. This panel keeps no history.</p>
    {/if}
  </div>
{:else}
  <div class="comfort" data-testid="climate-detail">
    {#if comfort.zones.length > 0}
      <div class="zones">
        {#each comfort.zones as zone (zone.entry.key)}
          {@const members = floors.grouped.get(zone.entry.key)}
          <div class="floor">
            <article class="card fact" data-testid="detail-{zone.entry.key}" data-tone={zone.tone} class:warm={zone.status[1][1] === 'Heating'} class:cool={zone.status[1][1] === 'Cooling'}>
              <div class="climate-head">
                <h2>{zone.entry.label}</h2>
                <button type="button" class="chip" data-testid="open-{zone.entry.key}" aria-label="Details for {zone.entry.label}" onclick={() => open(zone.entry.key)}>Details</button>
              </div>
              {@render readings(zone)}
            </article>
            {#if members}{@render tiles(members, zone.entry.label)}{/if}
          </div>
        {/each}
      </div>
    {/if}
    {#each floors.sections as section (section.title)}
      <section data-testid="climate-section">
        <h2>{section.title}</h2>
        {@render tiles(section.entries)}
      </section>
    {/each}
    {#if entries.length === 0}
      <p class="card muted">This is no longer reported.</p>
    {/if}
  </div>
{/if}

<style>
  /* Takes the place of the sheets: the rest of the detail, scrolled by touch. Colors come from the role tokens. */
  .comfort {
    display: flex;
    flex: 1;
    flex-direction: column;
    gap: var(--gap);
    min-height: 0;
    overflow-y: auto;
    touch-action: pan-y;
  }

  /* Thermostats side by side, up to four across, then on another row. */
  .zones {
    display: grid;
    flex: none;
    grid-template-columns: repeat(auto-fit, minmax(400px, 1fr));
    gap: var(--gap);
  }

  .floor { min-width: 0; }
  .floor .tiles { grid-template-columns: repeat(2, minmax(0, 1fr)); }

  .climate-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: var(--gap);
  }

  .climate-head > h2 { min-width: 0; }

  .climate-head > button {
    flex: none;
    min-height: 48px;
    background: var(--high);
  }

  /* Two columns under each controller. Unmatched readings stay four across. */
  section { flex: none; }

  .tiles {
    display: grid;
    grid-template-columns: repeat(4, minmax(0, 1fr));
    gap: var(--gap);
    margin-top: 8px;
  }

  .tile {
    min-height: 64px;
    display: flex;
    flex-direction: column;
    gap: 6px;
    overflow-wrap: anywhere;
    touch-action: pan-y;
  }

  .tile-value {
    font: var(--value);
    letter-spacing: -1px;
  }

  [data-tone='on'] > .tile-value { color: var(--primary); }

  [data-tone='na'] > .tile-value {
    color: var(--muted);
    font-style: italic;
  }

  .temps {
    display: flex;
    flex-wrap: wrap;
    align-items: flex-end;
    gap: 8px 24px;
  }

  /* The buttons that move the target stand beside it. Quiet, so that only the mode in use is filled. */
  .temps > :global(.actions) { flex: 1 1 200px; }
  .temps > :global(.steps) { flex: 1 1 320px; }
  .temps > :global([role='status']) { flex-basis: 100%; }
  .comfort .temps > :global(.actions > button) {
    background: var(--high);
    color: var(--ink);
    font-size: 24px;
  }

  .temp {
    display: flex;
    flex-direction: column;
  }

  .num {
    font: var(--headline);
    letter-spacing: -1.5px;
  }

  .temp:first-child > .num {
    font: var(--display);
    letter-spacing: -3px;
  }

  .none {
    color: var(--muted);
    font: var(--title);
    font-style: italic;
  }

  .facts.status {
    display: flex;
    flex-wrap: wrap;
    align-items: baseline;
    gap: 4px 12px;
  }

  .status > dd {
    margin-right: 16px;
    font: var(--title);
  }

  /* What the system does now shows from across the room, in the colours Home uses. */
  dd.warm { color: var(--warm); }
  dd.cool { color: var(--cool); }
  article.warm { background: color-mix(in oklab, var(--warm) 14%, var(--surface)); }
  article.cool { background: color-mix(in oklab, var(--cool) 14%, var(--surface)); }

  /* On a small display each sensor takes one line, so that they all fit under their floor. */
  @media (max-height: 800px) {
    .floor .tile {
      flex-direction: row;
      align-items: center;
      justify-content: space-between;
      min-height: 48px;
      padding: 4px 14px;
      font-size: 16px;
    }
    .floor .tile > span { font: 500 16px/1.2 var(--font); letter-spacing: 0; }
  }
</style>
