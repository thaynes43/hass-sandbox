<script lang="ts">
  import type { Config } from '../core/photo-settings.ts'

  let { config, people, change, partial }: {
    partial: (value: boolean) => void
    config: Config
    people: string[]
    change: (next: Config) => void
  } = $props()

  const id = $props.id()
  let favorite = $state.raw('')
  let aliasName = $state.raw('')
  let city = $state.raw('')
  let region = $state.raw('')
  let country = $state.raw('')
  const aliasEntries = $derived(Object.entries(config.location_aliases))
  const availablePeople = $derived(people.filter(name => !config.favorite_people.includes(name)))
  const name = $derived(aliasName.trim())
  const duplicate = $derived(Object.hasOwn(config.location_aliases, name))
  const reserved = $derived(['__proto__', 'prototype', 'constructor'].includes(name))
  const hasLocation = $derived(Boolean(city.trim() || region.trim() || country.trim()))

  $effect(() => partial(!!(favorite || name || hasLocation)))

  function update(patch: Partial<Config>) {
    change({ ...config, ...patch })
  }

  function addFavorite() {
    if (!people.includes(favorite) || config.favorite_people.includes(favorite) || config.favorite_people.length >= 2048) return
    update({ favorite_people: [...config.favorite_people, favorite] })
    favorite = ''
  }

  function editAlias(aliasName: string, field: 'city' | 'state' | 'country', value: string) {
    const alias = { ...config.location_aliases[aliasName] }
    if (value.trim()) alias[field] = value
    else delete alias[field]
    update({ location_aliases: { ...config.location_aliases, [aliasName]: alias } })
  }

  function addAlias() {
    if (!name || duplicate || reserved || !hasLocation || aliasEntries.length >= 64) return
    const alias: Config['location_aliases'][string] = {}
    if (city.trim()) alias.city = city.trim()
    if (region.trim()) alias.state = region.trim()
    if (country.trim()) alias.country = country.trim()
    update({ location_aliases: { ...config.location_aliases, [name]: alias } })
    aliasName = city = region = country = ''
  }

  function removeAlias(name: string) {
    if (config.filters.some(filter => filter.location === name)) return
    const aliases = { ...config.location_aliases }
    delete aliases[name]
    update({ location_aliases: aliases })
  }
</script>

<div class="preferences" data-testid="photo-preferences">
  <label>
    <span>Photos per batch</span>
    <input type="number" min="1" max="1000" step="1" required value={config.num_photos} oninput={(event) => update({ num_photos: event.currentTarget.valueAsNumber })} />
  </label>
  <label>
    <span>Refresh every (minutes)</span>
    <input type="number" min="1" max="525600" step="1" required value={config.update_interval_minutes} oninput={(event) => update({ update_interval_minutes: event.currentTarget.valueAsNumber })} />
  </label>
  <label>
    <span>People suggestions</span>
    <input type="number" min="1" max="99" step="1" required value={config.people_cutoff} oninput={(event) => update({ people_cutoff: event.currentTarget.valueAsNumber })} />

  </label>
  <label class="check">
    <input type="checkbox" checked={config.show_favorite_people_only} onchange={(event) => update({ show_favorite_people_only: event.currentTarget.checked })} />
    <span>Suggest favorite people only</span>
  </label>

  <section class="wide collection" aria-label="Favorite people">
    <strong>Favorite people</strong>

    {#if config.favorite_people.length}
      <div class="chips">
        {#each config.favorite_people as person, index (index)}
          <button type="button" class="person" aria-label="Remove {person} from favorites" onclick={() => update({ favorite_people: config.favorite_people.filter((_, at) => at !== index) })}>
            <span>{person}{!people.includes(person) ? ' · unavailable' : ''}</span>
            <span aria-hidden="true">×</span>
          </button>
        {/each}
      </div>
    {:else}
      <small>No favorite people selected.</small>
    {/if}
    <div class="add-row">
      <label class="grow">
        <span>Add a favorite person</span>
        <select value={favorite} onchange={e => favorite = e.currentTarget.value} disabled={!availablePeople.length || config.favorite_people.length >= 2048}>
          <option value="">Choose a person</option>
          {#each availablePeople as person (person)}<option value={person}>{person}</option>{/each}
        </select>
      </label>
      <button type="button" disabled={!favorite || config.favorite_people.length >= 2048} onclick={addFavorite}>Add</button>
    </div>
  </section>

  <section class="wide collection" aria-label="Location aliases">
    <strong>Location aliases</strong>

    {#each aliasEntries as [aliasName, alias] (aliasName)}
      {@const used = config.filters.some(filter => filter.location === aliasName)}
      <fieldset class="alias">
        <legend>{aliasName}</legend>
        <div class="location-fields">
          <label>
            <span>City</span>
            <input maxlength="128" value={alias.city ?? ''} oninput={(event) => editAlias(aliasName, 'city', event.currentTarget.value)} />
          </label>
          <label>
            <span>State or region</span>
            <input maxlength="128" value={alias.state ?? ''} oninput={(event) => editAlias(aliasName, 'state', event.currentTarget.value)} />
          </label>
          <label>
            <span>Country</span>
            <input maxlength="128" value={alias.country ?? ''} oninput={(event) => editAlias(aliasName, 'country', event.currentTarget.value)} />
          </label>
        </div>
        <div class="alias-foot">
          <small>{used ? 'In use by a filter.' : 'At least one location field is required.'}</small>
          <button type="button" disabled={used} aria-label="Remove location alias {aliasName}" onclick={() => removeAlias(aliasName)}>Remove</button>
        </div>
      </fieldset>
    {:else}
      <small>No location aliases yet.</small>
    {/each}

    <fieldset class="alias new-alias">
      <legend>Add a location alias</legend>
      <label>
        <span>Name</span>
        <input id="{id}-alias" maxlength="128" value={aliasName} oninput={e => aliasName = e.currentTarget.value} placeholder="For example, Home" aria-invalid={duplicate || reserved} aria-describedby="{id}-alias-help" />
      </label>
      <div class="location-fields">
        <label><span>City</span><input maxlength="128" value={city} oninput={e => city = e.currentTarget.value} /></label>
        <label><span>State or region</span><input maxlength="128" value={region} oninput={e => region = e.currentTarget.value} /></label>
        <label><span>Country</span><input maxlength="128" value={country} oninput={e => country = e.currentTarget.value} /></label>
      </div>
      <div class="alias-foot">
        <small id="{id}-alias-help" role="status">{duplicate ? 'Name already used.' : reserved ? 'Choose another alias name.' : aliasEntries.length >= 64 ? 'Up to 64 aliases can be configured.' : 'Name and one location required.'}</small>
        <button type="button" disabled={!name || duplicate || reserved || !hasLocation || aliasEntries.length >= 64} onclick={addAlias}>Add alias</button>
      </div>
    </fieldset>
  </section>
</div>

<style>
  .preferences { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 20px; grid-column: 1 / -1; min-width: 0; }
  label, .collection { display: grid; align-content: start; gap: 8px; min-width: 0; }
  .wide { grid-column: 1 / -1; }
  .collection { padding-top: 20px; border-top: 1px solid var(--line); gap: 12px; }
  strong { font-size: 19px; font-weight: 550; }
  small { color: var(--muted); font-size: 14px; line-height: 1.5; }
  .check { display: flex; align-items: center; gap: 12px; }
  .add-row, .alias-foot { display: flex; align-items: end; gap: 12px; }
  .grow, .alias-foot small { flex: 1; min-width: 0; }
  .chips { display: flex; flex-wrap: wrap; gap: 8px; }
  .person { display: inline-flex; align-items: center; gap: 12px; background: var(--selected); color: var(--on-selected); }
  .person span:first-child { overflow-wrap: anywhere; }
  .person span:last-child { font-size: 22px; }
  .alias { display: grid; gap: 14px; min-width: 0; margin: 0; padding: 14px; border: 1px solid var(--line); border-radius: var(--control); }
  legend { max-width: 100%; padding: 0 6px; color: var(--ink); font-size: 17px; overflow-wrap: anywhere; }
  .location-fields { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 12px; }
  .alias-foot { align-items: center; justify-content: space-between; }
  .alias-foot button { flex-shrink: 0; }
  @media (max-width: 560px) {
    .preferences, .location-fields { grid-template-columns: minmax(0, 1fr); }
    .alias-foot { align-items: start; flex-direction: column; }
    .alias-foot button { align-self: end; }
  }
</style>
