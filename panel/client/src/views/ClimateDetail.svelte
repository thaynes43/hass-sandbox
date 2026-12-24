<script lang="ts">
  import { onMount, tick } from 'svelte'
  import { NOT_REPORTED, comfortView, groupReadings, sensorReading, type Zone } from '../core/comfort-view.ts'
  import { type Entry } from '../core/view-model.ts'
  import { connectThermostats, type Thermostats } from '../core/thermostat-connection.ts'
  import { offers } from '../core/thermostat.ts'
  import ThermostatKeys from './ThermostatKeys.svelte'
  import Icon from '../shell/Icon.svelte'
  import FactCard from './FactCard.svelte'
  import Facts from './Facts.svelte'
  import History from './History.svelte'

  // Readings remain independent of the optional device controls. `stale` marks held values while the link is down.
  let { entries, now, stale }: { entries: readonly Entry[]; now: number; stale?: boolean } = $props()

  const comfort = $derived(comfortView(entries, now))
  const floors = $derived(groupReadings(comfort))
  // One for both thermostats, in the list and on their own: a change on its way outlives a tap on Details.
  let link = $state.raw<Thermostats>()
  if (import.meta.env.VITE_PANEL_CONTROLS === '1') {
    onMount(() => {
      link = connectThermostats()
      return link.close
    })
  }

  // The reading on view, with how far the list was scrolled. It is looked up live, so a change or a removal shows here too.
  let opened: { key: string; top: number } | null = $state.raw(null)
  const zone = $derived(comfort.zones.find(({ entry }) => entry.key === opened?.key))
  const sensor = $derived(comfort.others.find(({ key }) => key === opened?.key))
  const past = $derived(zone?.entry ?? sensor)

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

{#snippet temps(rows: Zone['temps'])}
  {#each rows as [name, value] (name)}
    <p class="temp">
      <span class="muted">{name}</span>
      <span class="{value ? 'num' : 'none'}">{value ?? NOT_REPORTED}</span>
    </p>
  {/each}
{/snippet}

{#snippet status(zone: Zone)}
  <dl class="facts status">
    {#each zone.status as [name, value] (name)}
      <div><dt class="muted">{name}</dt>
        <dd class:warm={value === 'Heating'} class:cool={value === 'Cooling'}>{value}</dd></div>
    {/each}
  </dl>
{/snippet}

{#snippet readings(zone: Zone)}
  {#if zone.live}
    <div class="temps">
      {@render temps(zone.temps.slice(0, 1))}
      {@render status(zone)}
    </div>
    {#if import.meta.env.VITE_PANEL_CONTROLS === '1' && link && !stale}
      <ThermostatKeys entry={zone.entry} {link}><div class="temps">{@render temps(zone.temps.slice(1))}</div></ThermostatKeys>
    {:else}
      <div class="temps">{@render temps(zone.temps.slice(1))}</div>
    {/if}
  {:else}
    <p class="big">{zone.mode}</p>
    {@render status(zone)}
  {/if}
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
        <Facts rows={[...(zone.gap ? [['Compared with target', zone.gap]] : []), ...offers(zone.entry).rows, ...zone.rows]} />
      </article>
    {:else if sensor}
      <FactCard entry={sensor} {now} reading={sensorReading(sensor, now)} />
    {:else}
      <p class="card muted" role="status">This reading is no longer reported.</p>
    {/if}
    {#if past}<History entry={past} />{/if}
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

  .comfort > :global(.card) { flex: none; }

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
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 6px 12px;
    min-height: clamp(48px, 6.6vh, 72px);
    padding-block: 4px;
    font: 500 clamp(16px, 1.9vh, 20px)/1.2 var(--font);
    overflow-wrap: anywhere;
    touch-action: pan-y;
  }

  .tile > span { font: inherit; }
  .tile > .tile-value { flex: none; max-width: 60%; font-size: 1.2em; }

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

  /* Beside the number, on as many lines as the room beside it needs. A name stays with its value. */
  .facts.status {
    display: flex;
    flex: 1 1 240px;
    flex-wrap: wrap;
    gap: 4px 24px;
    margin: 0;
    padding: 0;
    border: 0;
  }

  .status > div { display: flex; align-items: baseline; gap: 10px; }
  .status dd { font: var(--title); }

  /* What the system does now shows from across the room, in the colours Home uses. */
  dd.warm { color: var(--warm); }
  dd.cool { color: var(--cool); }
  article.warm { background: color-mix(in oklab, var(--warm) 14%, var(--surface)); }
  article.cool { background: color-mix(in oklab, var(--cool) 14%, var(--surface)); }
</style>
