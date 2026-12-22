<script lang="ts">
  import type { Config, Filter } from '../core/photo-settings.ts'

  let { filter, config, people, albums, aliases, change }: {
    config: Config
    filter: Filter
    people: string[]
    albums: string[]
    aliases: string[]
    change: (next: Filter) => void
  } = $props()

  const id = $props.id()
  let person = $state.raw('')

  const suggestions = $derived(people.filter(name => !filter.people?.includes(name) &&
    (!config.show_favorite_people_only || config.favorite_people.includes(name))).slice(0, config.people_cutoff))

  function update(patch: Partial<Filter>) {
    const next = { ...filter, ...patch }
    if (next.randomize !== false) delete next.randomize
    if (!next.favorites_only) delete next.favorites_only
    if (next.search_pool_size === undefined || next.search_pool_size === 250) delete next.search_pool_size
    for (const key of ['search_query', 'album_name', 'location', 'taken_after', 'taken_before'] as const) {
      if (!next[key]) delete next[key]
    }
    if (!next.people?.length) delete next.people
    if (!next.recurring_date_ranges?.length) delete next.recurring_date_ranges
    change(next)
  }

  function selection(value: string) {
    if (value !== 'all_photos' && value !== 'search' && value !== 'album') return
    update({ selection: value })
  }

  function addPerson() {
    const name = person.trim()
    if (!name || filter.people?.includes(name)) return
    update({ people: [...(filter.people ?? []), name] })
    person = ''
  }

  function range(index: number, endpoint: 'start' | 'end', value: string) {
    update({ recurring_date_ranges: (filter.recurring_date_ranges ?? []).map((item, at) => {
      if (at !== index) return item
      const next = { ...item, [endpoint]: value }
      if (!next.end) delete next.end
      return next
    }) })
  }
</script>

{#snippet dateLimit(field: 'taken_after' | 'taken_before', label: string)}
  <label>
    <span>{label}</span>
    <input
      type={(filter[field]?.length ?? 0) > 10 ? 'text' : 'date'}
      value={filter[field] ?? ''}
      oninput={(event) => update({ [field]: event.currentTarget.value })}
    />
    {#if (filter[field]?.length ?? 0) > 10}
      <small>Saved time and time zone are preserved. Clear to choose a date.</small>
    {/if}
  </label>
{/snippet}

<section class="filter-editor" aria-label="Filter details" data-testid="photo-filter-editor">
  <label>
    <span>Filter name</span>
    <input value={filter.name} required oninput={(event) => update({ name: event.currentTarget.value })} />
  </label>
  <label>
    <span>Choose photos from</span>
    <select value={filter.selection} onchange={(event) => selection(event.currentTarget.value)}>
      <option value="all_photos">All photos</option>
      <option value="search">Search</option>
      <option value="album">Album</option>
    </select>
  </label>

  {#if filter.selection === 'search'}
    <label class="wide">
      <span>Search for</span>
      <input value={filter.search_query ?? ''} placeholder="Beach sunsets, birthday parties…" required oninput={(event) => update({ search_query: event.currentTarget.value })} />
    </label>
    {#if filter.randomize !== false}
      <label>
        <span>Search pool size</span>
        <input type="number" min="1" max="1000" step="1" value={filter.search_pool_size ?? 250} onchange={(event) => update({ search_pool_size: Number.isFinite(event.currentTarget.valueAsNumber) ? event.currentTarget.valueAsNumber : undefined })} />
        <small>Randomly choose from this many search results.</small>
      </label>
    {/if}
  {:else if filter.selection === 'album'}
    <label class="wide">
      <span>Album</span>
      <input value={filter.album_name ?? ''} list="{id}-albums" placeholder="Choose or type an album name" required oninput={(event) => update({ album_name: event.currentTarget.value })} />
    </label>
    <datalist id="{id}-albums">
      {#each albums as album (album)}<option value={album}></option>{/each}
    </datalist>
  {/if}

  <div class="wide people">
    <label for="{id}-person">People</label>
    {#if filter.people?.length}
      <div class="chips">
        {#each filter.people as name, index (index)}
          <button type="button" class="person" aria-label="Remove {name}" onclick={() => update({ people: filter.people?.filter((_, at) => at !== index) })}>
            {name}<span aria-hidden="true">×</span>
          </button>
        {/each}
      </div>
    {/if}
    <div class="chips">
      {#each suggestions as name (name)}
        <button type="button" onclick={() => update({people: [...(filter.people ?? []), name]})}>+ {name}</button>
      {/each}
    </div>
    <div class="add-row">
      <input id="{id}-person" value={person} oninput={e => person = e.currentTarget.value} list="{id}-people" placeholder="Choose or type a person’s name" onkeydown={(event) => {
        if (event.key === 'Enter') { event.preventDefault(); addPerson() }
      }} />
      <button type="button" disabled={!person.trim() || filter.people?.includes(person.trim())} onclick={addPerson}>Add</button>
    </div>
    <datalist id="{id}-people">
      {#each people.filter(name => !filter.people?.includes(name)) as name (name)}<option value={name}></option>{/each}
    </datalist>
  </div>

  <label class="wide">
    <span>Location</span>
    <input value={filter.location ?? ''} list="{id}-locations" placeholder="Location alias or Immich city name" oninput={(event) => update({ location: event.currentTarget.value })} />
  </label>
  <datalist id="{id}-locations">
    {#each aliases as alias (alias)}<option value={alias}></option>{/each}
  </datalist>

  {@render dateLimit('taken_after', 'Taken after')}
  {@render dateLimit('taken_before', 'Taken before')}

  <div class="wide recurring">
    <div class="range-heading">
      <span>On these days, every year</span>
      <button type="button" onclick={() => update({ recurring_date_ranges: [...(filter.recurring_date_ranges ?? []), { start: '01-01' }] })}>Add dates</button>
    </div>
    <small>Use MM-DD. Leave the end empty for a single day. Dates include both ends and can cross New Year.</small>
    {#each filter.recurring_date_ranges ?? [] as item, index (index)}
      <div class="date-range">
        <label>
          <span>From</span>
          <input aria-label="Date range {index + 1} start" value={item.start} placeholder="MM-DD" maxlength="5" pattern="[0-9]{2}-[0-9]{2}" required oninput={(event) => range(index, 'start', event.currentTarget.value)} />
        </label>
        <label>
          <span>Through</span>
          <input aria-label="Date range {index + 1} end" value={item.end ?? ''} placeholder="Same day" maxlength="5" pattern="[0-9]{2}-[0-9]{2}" oninput={(event) => range(index, 'end', event.currentTarget.value)} />
        </label>
        <button type="button" aria-label="Remove date range {index + 1}" onclick={() => update({ recurring_date_ranges: filter.recurring_date_ranges?.filter((_, at) => at !== index) })}>Remove</button>
      </div>
    {/each}
    {#if !filter.recurring_date_ranges?.length}<small>Any day of the year can match.</small>{/if}
  </div>

  <label class="check">
    <input type="checkbox" checked={filter.favorites_only ?? false} onchange={(event) => update({ favorites_only: event.currentTarget.checked })} />
    <span>Favorited photos only</span>
  </label>
  <label class="check">
    <input type="checkbox" checked={filter.randomize !== false} disabled={filter.selection === 'all_photos'} onchange={(event) => update({ randomize: event.currentTarget.checked })} />
    <span>Randomize{filter.selection === 'all_photos' ? ' (always on)' : ''}</span>
  </label>
</section>

<style>
  .filter-editor { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 20px; grid-column: 1 / -1; min-width: 0; }
  label { display: grid; align-content: start; gap: 8px; min-width: 0; }
  .wide { grid-column: 1 / -1; }
  small { color: var(--muted); font-size: 14px; line-height: 1.5; }
  .people, .recurring { display: grid; gap: 10px; }
  .add-row, .range-heading, .chips { display: flex; align-items: center; gap: 10px; }
  .add-row input { flex: 1; min-width: 0; }
  .range-heading { justify-content: space-between; }
  .chips { flex-wrap: wrap; }
  .person { display: inline-flex; align-items: center; gap: 12px; background: var(--selected); color: var(--on-selected); }
  .person span { font-size: 22px; }
  .date-range { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)) auto; align-items: end; gap: 10px; }
  .check { display: flex; align-items: center; gap: 12px; }
  @media (max-width: 560px) {
    .filter-editor { grid-template-columns: minmax(0, 1fr); gap: 16px; }
    .date-range { grid-template-columns: repeat(2, minmax(0, 1fr)); }
    .date-range button { grid-column: 1 / -1; justify-self: end; }
  }
</style>
