<script lang="ts">
  import type { Snippet } from 'svelte'
  import type { Config, Field, Filter, Form } from '../core/photo-settings.ts'

  type Value = string | number | boolean | undefined

  // One form for both pages: a filter, or the preferences when there is none. The gateway says which fields there
  // are, with their words and limits. Save asks the inputs themselves, so what a source does not have is not drawn.
  let { form, config, filter, people, albums, change, partial, left }: {
    form: Form
    config: Config
    filter?: Filter
    people: string[]
    albums: string[]
    /** Takes the filter, or the preferences when there is none. */
    change: (next: Filter & Config) => void
    partial: (value: boolean) => void
    /** Says that something is not added yet, if somebody wants to go on without it. */
    left: Snippet<[string, () => void]>
  } = $props()

  const id = $props.id()
  // What is typed or chosen, and not added yet.
  let person = $state.raw('')
  let place = $state.raw<Record<string, string>>({})

  const { most, places, words } = $derived(form)
  const value = $derived({ ...filter ?? config } as Record<string, unknown> as Record<string, Value>)
  const aliases = $derived(Object.entries(config.location_aliases))
  const chosen = $derived(filter ? filter.people ?? [] : config.favorite_people)
  const free = $derived(people.filter(name => !chosen.includes(name)))
  const added = $derived(person.trim())
  const name = $derived((place.name ?? '').trim())
  const spot = $derived<Record<string, string>>(Object.fromEntries(places.map(({ key }) => [key, (place[key] ?? '').trim()]).filter(([, text]) => text)))
  const wrong = $derived(Object.hasOwn(config.location_aliases, name) ? words.taken
    : ['__proto__', 'prototype', 'constructor'].includes(name) ? words.reserved : '')
  const where = $derived(Object.values(spot)[0])

  $effect(() => partial(!!(added || name || where)))

  /** A filter does not name what it has anyway. */
  function set(key: string, to: unknown, none?: unknown) {
    const next: Record<string, unknown> = { ...value, [key]: to }
    if (filter && key !== 'name' && (to === none || Number.isNaN(to) || (to as string).length === 0)) delete next[key]
    change(next as unknown as Filter & Config)
  }

  const choose = (names: string[]) => set(filter ? 'people' : 'favorite_people', names)
  const rename = (name: string, to: Record<string, string>) => set('location_aliases', { ...config.location_aliases, [name]: to })

  function add(name: string) {
    // A filter takes any name that is typed, and the gateway says whether Immich has it.
    if (!name || !(filter ? !chosen.includes(name) : free.includes(name) && chosen.length < most.people)) return
    choose([...chosen, name])
    if (name === added) person = ''
  }
</script>

{#snippet entry(f: Field, now: Value, to: (value: string | number | boolean) => void)}
  {#if f.kind === 'checkbox'}
    <label class="row">
      <input type="checkbox" checked={!!(now ?? f.none)} disabled={f.off} onchange={e => to(e.currentTarget.checked)} />
      <span>{f.label}</span>
    </label>
  {:else}
    {@const number = f.kind === 'number'}
    {@const long = f.kind === 'date' && String(now ?? '').length > 10}
    {@const read = (e: { currentTarget: globalThis.HTMLInputElement }) => to(number ? e.currentTarget.valueAsNumber : e.currentTarget.value)}
    <label class:wide={f.wide}>
      <span>{f.label}</span>
      {#if f.choices}
        <select value={now} onchange={e => to(e.currentTarget.value)}>
          {#each f.choices as [option, name] (option)}<option value={option}>{name}</option>{/each}
        </select>
      {:else}
        {@const from = f.from === 'albums' ? albums : f.from && aliases.map(([name]) => name)}
        <!-- A number with a value of its own is read when it is done, or that would come back while somebody types. -->
        <input type={long ? 'text' : f.kind ?? 'text'} value={now ?? f.none ?? ''} required={f.required} placeholder={f.example}
          min={number ? 1 : undefined} max={f.max} step={number ? 1 : undefined} maxlength={f.length} list={from && `${id}-${f.key}`}
          oninput={e => f.none || read(e)} onchange={e => f.none && read(e)} />
        {#if from}{@render list(f.key, from)}{/if}
        {#if long || f.hint}<small>{long ? words.zone : f.hint}</small>{/if}
      {/if}
    </label>
  {/if}
{/snippet}

{#snippet list(key: string, from: readonly string[])}
  <datalist id="{id}-{key}">{#each from as item (item)}<option value={item}></option>{/each}</datalist>
{/snippet}

{#snippet chips()}
  <div class="row chips">
    {#each chosen as name, index (index)}
      <button type="button" class="tint" aria-label="Remove {name}{filter ? '' : ' from favorites'}" onclick={() => choose(chosen.toSpliced(index, 1))}>
        {name}{filter || people.includes(name) ? '' : ' · unavailable'}<span aria-hidden="true">×</span>
      </button>
    {/each}
  </div>
{/snippet}

<section class="form" class:filter aria-label={filter && 'Filter details'} data-testid={filter ? 'photo-filter-editor' : 'photo-preferences'}>
  {#each form[filter?.selection ?? 'preferences'] as f (f.key)}
    {#if f.key === 'people'}
      <div class="wide group">
        <label for="{id}-person">{f.label}</label>
        {#if chosen.length}{@render chips()}{/if}
        <div class="row chips">
          {#each free.filter(name => !config.show_favorite_people_only || config.favorite_people.includes(name)).slice(0, config.people_cutoff) as name (name)}
            <button type="button" onclick={() => add(name)}>+ {name}</button>
          {/each}
        </div>
        <div class="row">
          <input id="{id}-person" class="grow" value={person} oninput={e => person = e.currentTarget.value} list="{id}-people" placeholder={words.person} onkeydown={event => {
            if (event.key === 'Enter') { event.preventDefault(); add(added) }
          }} />
          <button type="button" disabled={!added || chosen.includes(added)} onclick={() => add(added)}>Add</button>
        </div>
        {@render left(added, () => person = '')}
        {@render list(f.key, free)}
      </div>
    {:else if f.key === 'recurring_date_ranges'}
      {@const ranges = filter?.recurring_date_ranges ?? []}
      <div class="wide group">
        <div class="row">
          <span class="grow">{f.label}</span>
          <button type="button" onclick={() => set(f.key, [...ranges, { start: '01-01' }])}>Add dates</button>
        </div>
        <small>{words.days}</small>
        {#each ranges as range, index (index)}
          <div class="date-range">
            {#each ['start', 'end'] as const as side (side)}
              {@const end = side === 'end'}
              <label>
                <span>{end ? 'Through' : 'From'}</span>
                <input aria-label="Date range {index + 1} {side}" value={range[side] ?? ''} placeholder={end ? 'Same day' : 'MM-DD'} maxlength="5" pattern="[0-9]{'{2}'}-[0-9]{'{2}'}" required={!end}
                  oninput={e => {
                    const next = { ...range, [side]: e.currentTarget.value }
                    if (!next.end) delete next.end
                    set(f.key, ranges.with(index, next))
                  }} />
              </label>
            {/each}
            <button type="button" aria-label="Remove date range {index + 1}" onclick={() => set(f.key, ranges.toSpliced(index, 1))}>Remove</button>
          </div>
        {:else}<small>{words.anyday}</small>{/each}
      </div>
    {:else if !f.with || value[f.with] !== false}
      {@render entry(f, value[f.key], to => set(f.key, to, f.none))}
    {/if}
  {/each}

  {#if !filter}
    <section class="wide group" aria-label={words.favorites}>
      <strong>{words.favorites}</strong>
      {#if chosen.length}{@render chips()}{:else}<small>{words.nobody}</small>{/if}
      <div class="row foot">
        <label class="grow">
          <span>{words.favorite}</span>
          <select value={person} onchange={e => person = e.currentTarget.value} disabled={!free.length || chosen.length >= most.people}>
            <option value="">{words.choose}</option>
            {#each free as name (name)}<option value={name}>{name}</option>{/each}
          </select>
        </label>
        <button type="button" disabled={!person || chosen.length >= most.people} onclick={() => add(person)}>Add</button>
      </div>
      {@render left(person, () => person = '')}
    </section>

    <section class="wide group" aria-label={words.aliases}>
      <strong>{words.aliases}</strong>
      {#each aliases as [name, at] (name)}
        {@const used = config.filters.some(filter => filter.location === name)}
        <fieldset>
          <legend>{name}</legend>
          <div class="places">
            {#each places as f (f.key)}{@render entry(f, at[f.key as 'city'], to => {
              const next = { ...at, [f.key]: String(to) }
              if (!String(to).trim()) delete next[f.key as 'city']
              rename(name, next)
            })}{/each}
          </div>
          <div class="row ends">
            <small class="grow">{used ? words.used : words.needed}</small>
            <button type="button" disabled={used} aria-label="Remove location alias {name}" onclick={() => set('location_aliases', Object.fromEntries(aliases.filter(([other]) => other !== name)))}>Remove</button>
          </div>
        </fieldset>
      {:else}
        <small>{words.noalias}</small>
      {/each}

      <fieldset>
        <legend>{words.alias}</legend>
        <label>
          <span>Name</span>
          <input id="{id}-alias" maxlength="128" value={place.name ?? ''} oninput={e => place = { ...place, name: e.currentTarget.value }} placeholder={words.example} aria-invalid={!!wrong} aria-describedby="{id}-help" />
        </label>
        <div class="places">
          {#each places as f (f.key)}{@render entry(f, place[f.key], to => place = { ...place, [f.key]: String(to) })}{/each}
        </div>
        <div class="row ends">
          <small class="grow" id="{id}-help" role="status">{wrong || (aliases.length >= most.aliases ? words.full : words.both)}</small>
          <button type="button" disabled={!name || !!wrong || !where || aliases.length >= most.aliases} onclick={() => { rename(name, spot); place = {} }}>Add alias</button>
        </div>
        {@render left(name || where, () => place = {})}
      </fieldset>
    </section>
  {/if}
</section>

<style>
  .form { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 20px; }
  label:not(.row), .group { display: grid; align-content: start; gap: 8px; min-width: 0; }
  .wide { grid-column: 1 / -1; }
  .group { gap: 10px; }
  section.group { padding-top: 20px; border-top: 1px solid var(--line); gap: 12px; }
  strong { font-size: 19px; font-weight: 550; }
  .foot { align-items: end; }
  .chips { flex-wrap: wrap; }
  .tint span { font-size: 22px; }
  .date-range { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)) auto; align-items: end; gap: 10px; }
  fieldset { display: grid; gap: 14px; min-width: 0; margin: 0; padding: 14px; border: 1px solid var(--line); border-radius: var(--control); }
  legend { max-width: 100%; padding: 0 6px; color: var(--ink); font-size: 17px; }
  .places { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 12px; }
  .ends button { flex-shrink: 0; }
  @media (max-width: 560px) {
    .form, .places { grid-template-columns: minmax(0, 1fr); }
    .filter { gap: 16px; }
    .date-range { grid-template-columns: repeat(2, minmax(0, 1fr)); }
    .date-range button { grid-column: 1 / -1; justify-self: end; }
    .ends { align-items: start; flex-direction: column; }
    .ends button { align-self: end; }
  }
</style>
