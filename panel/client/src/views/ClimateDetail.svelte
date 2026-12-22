<script lang="ts">
  import { tick } from 'svelte'
  import { NOT_REPORTED, comfortView, sensorReading, sensorSections, type Zone } from '../core/comfort-view.ts'
  import { type Entry } from '../core/view-model.ts'
  import Icon from '../shell/Icon.svelte'
  import FactCard from './FactCard.svelte'
  import Facts from './Facts.svelte'
  import DeviceActions from './DeviceActions.svelte'

  // Readings remain independent of the optional device controls. `stale` marks held values while the link is down.
  let { entries, now, stale = false }: { entries: readonly Entry[]; now: number; stale?: boolean } = $props()

  const comfort = $derived(comfortView(entries, now))
  const sections = $derived(sensorSections(comfort.others))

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
  {#if zone.live}
    <div class="temps">
      {#each zone.temps as [name, value] (name)}
        <p class="temp">
          <span class="muted">{name}</span>
          <span class={value ? 'num' : 'none'}>{value ?? NOT_REPORTED}</span>
        </p>
      {/each}
    </div>
    {#if import.meta.env.VITE_PANEL_CONTROLS === '1'}<DeviceActions entry={zone.entry} />{/if}
  {:else}
    <p class="big">{zone.mode}</p>
  {/if}
  <dl class="facts status">
    {#each zone.status as [name, value] (name)}
      <dt class="muted">{name}</dt>
      <dd>{value}</dd>
    {/each}
  </dl>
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
      <article class="card fact" data-testid="detail-{zone.entry.key}" data-tone={zone.tone}>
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
          <article class="card fact" data-testid="detail-{zone.entry.key}" data-tone={zone.tone}>
            <div class="climate-head">
              <h2>{zone.entry.label}</h2>
              <button type="button" class="chip" data-testid="open-{zone.entry.key}" aria-label="Details for {zone.entry.label}" onclick={() => open(zone.entry.key)}>Details</button>
            </div>
            {@render readings(zone)}
          </article>
        {/each}
      </div>
    {/if}
    {#each sections as section (section.title)}
      <section data-testid="climate-section">
        <h2>{section.title}</h2>
        <div class="tiles">
          {#each section.entries as entry (entry.key)}
            {@const reading = sensorReading(entry, now)}
            <button type="button" class="card tile" data-testid="open-{entry.key}" data-tone={reading.tone} onclick={() => open(entry.key)}>
              <span class="muted">{entry.label}</span>
              <span class="tile-value">{reading.value}</span>
            </button>
          {/each}
        </div>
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

  .climate-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: var(--gap);
  }

  .climate-head > h2 { min-width: 0; }

  .climate-head > button {
    flex: none;
    background: var(--high);
  }

  /* Sensors by type, four across. Each tile opens its own reading. */
  section { flex: none; }

  .tiles {
    display: grid;
    grid-template-columns: repeat(4, minmax(0, 1fr));
    gap: var(--gap);
    margin-top: 8px;
  }

  .tile {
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
    gap: 8px 40px;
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

  .status > dd {
    font: var(--title);
  }
</style>
