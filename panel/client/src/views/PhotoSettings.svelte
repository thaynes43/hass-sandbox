<script lang="ts">
  import { onMount } from 'svelte'
  import { photoSettings, type Settings, type Command, type Filter, type Config } from '../core/photo-settings.ts'
  import type { Entry } from '../core/view-model.ts'
  import { detail, themeOpen } from '../shell/runtime.ts'
  import Icon from '../shell/Icon.svelte'
  import Photo from './Photo.svelte'
  import PhotoFilter from './PhotoFilter.svelte'
  import PhotoPreferences from './PhotoPreferences.svelte'

  let { entries, epoch, visible, show }: {
    entries: readonly Entry[]; epoch: number; visible: boolean; show: (value: boolean) => void
  } = $props()
  let model = $state.raw<Settings | null>(null)
  let draft = $state.raw<Config | null>(null)
  let page = $state.raw<'filters' | 'preferences' | 'edit'>('filters')
  let index = $state.raw(0)
  let pending = $state.raw(false)
  let notice = $state.raw('')
  let failed = $state.raw(false)
  let prompt = $state.raw<'remove' | 'close' | 'reload' | null>(null)
  let unfinished = $state.raw(false)
  let seconds = $state.raw(0)
  let resume = $state.raw(0)
  const abort = new globalThis.AbortController()
  const frame = $derived(entries.find(entry => entry.photoRevision))
  const dirty = $derived(unfinished || (model && draft && model.config !== draft && JSON.stringify(model.config) !== JSON.stringify(draft)))
  const fetcher = $derived(entries.find(entry => ['idle', 'fetching', 'error'].includes(entry.state ?? '')))
  const playing = $derived(frame?.state === 'playing' || frame?.state === 'paused' ? frame.state === 'playing' : !model?.viewer.paused)
  const current = $derived(draft?.filters[index])
  const displayed = $derived(frame?.photoFilter ?? model?.config.filters[model.active]?.name)
  const visibleFilters = $derived(draft?.filters.map((filter, i) => ({ filter, i }))
    .sort((a, b) => Number(b.filter.name === displayed) - Number(a.filter.name === displayed)))
  const types = { all_photos: 'All photos', search: 'Search', album: 'Album' }

  // Closing or losing the live view drops the editor and its private data.
  onMount(() => {
    void request()
    function guard(event: globalThis.Event) {
      if (!dirty || $themeOpen) return
      if (event instanceof globalThis.KeyboardEvent) {
        if (event.key !== 'Escape') return
      } else if (!(event.target instanceof globalThis.Element && event.target.closest('#detail-back, .detail .close, .scrim, .rail a, .frame > header a, [data-testid=arrange]'))) return
      event.preventDefault()
      event.stopPropagation()
      prompt = 'close'
    }
    document.addEventListener('click', guard, true)
    document.addEventListener('keydown', guard, true)
    return () => {
      show(false)
      abort.abort()
      document.removeEventListener('click', guard, true)
      document.removeEventListener('keydown', guard, true)
    }
  })

  function stamp(time: unknown) {
    return typeof time === 'string' ? new Date(time).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' }) : ''
  }

  function open(next: typeof page, at = 0) {
    page = next
    index = at
    prompt = null
    if (!failed) notice = ''
  }

  async function request(body?: Command, event?: globalThis.Event) {
    if (pending || abort.signal.aborted || (body && (!event?.isTrusted || document.hidden || $themeOpen))) return
    pending = true
    failed = false
    notice = ''
    prompt = null
    try {
      const result = await photoSettings(epoch, abort.signal, body)
      if (abort.signal.aborted) return
      // Keep the live FactCards and their single frame mounted through admission.
      show(!!result)
      unfinished = false
      model = result
      draft = result?.config ?? null
      if (!result) return
      seconds = result.viewer.interval
      resume = result.viewer.resume
      if (body?.op === 'save') notice = 'Saved'
      else if (body?.op === 'refresh' || body?.op === 'fetch') notice = 'Fetch requested'
      if (!body) open('filters')
    } catch (error) {
      if (abort.signal.aborted) return
      show(true)
      failed = true
      notice = error instanceof Error && !(error instanceof TypeError) && !(error instanceof SyntaxError)
        ? error.message : 'Could not reach photo settings. Reload to check the frame.'
    } finally {
      pending = false
    }
  }

  function replace(filters: Filter[]) {
    if (draft) draft = { ...draft, filters }
  }

  function edit(next: Filter) {
    if (draft) replace(draft.filters.map((item, i) => i === index ? next : item))
  }

  function add() {
    if (!draft) return
    const at = draft.filters.length
    replace([...draft.filters, { name: '', selection: 'all_photos' }])
    open('edit', at)
  }

  function move(step: number) {
    if (!draft) return
    const next = draft.filters.slice()
    const [item] = next.splice(index, 1)
    index += step
    next.splice(index, 0, item)
    replace(next)
  }

  function confirm() {
    if (prompt === 'close') detail.set(null)
    else if (prompt === 'reload') void request()
    else if (prompt === 'remove' && draft) {
      replace(draft.filters.filter((_, i) => i !== index))
      open('filters')
    }
  }

  function save(event: globalThis.MouseEvent) {
    if (!model || !draft) return
    const invalid = document.querySelector<globalThis.HTMLInputElement>('.fetcher input:invalid')
    if (invalid) {
      invalid.reportValidity()
      return
    }
    void request({ op: 'save', revision: model.revision, config: draft }, event)
  }
</script>

{#if visible}
<div class="photo-settings" data-testid="photo-settings" class:viewer-only={!model}>
  <section class="viewer" aria-label="Photo frame">
    <header>
      <div class="grow">
        <small>Photo frame</small>
        <h2>{displayed || 'Current photo'}</h2>
      </div>
      {#if model}<span class="pill">{playing ? 'Playing' : 'Paused'}</span>{/if}
    </header>
    <span class="photo-frame">
      {#if frame?.photoRevision}<Photo revision={frame.photoRevision} album={frame.photoFilter} />
      {:else}<span class="muted">No photo available</span>{/if}
    </span>
    {#if model}
      {@const viewer = model.viewer}
      <div inert={pending || !!dirty} class="playback">
        <div class="row">
          <button type="button" aria-label="Previous photo" onclick={e => request({ op: 'previous' }, e)}><Icon name="back" /></button>
          <button class="grow" type="button" onclick={e => request({ op: 'pause', paused: playing }, e)}>{playing ? 'Pause' : 'Resume'}</button>
          <button type="button" aria-label="Next photo" onclick={e => request({ op: 'next' }, e)}><Icon name="next" /></button>
        </div>
        {#each ['interval', 'resume'] as key (key)}
          {@const interval = key === 'interval'}
          {@const value = interval ? seconds : resume}
          <div class="row">
            <label for="photo-{key}" class="grow">{interval ? 'Change photo every' : 'Resume after pause'}</label>
            <input id="photo-{key}" type="number" min={interval ? 1 : 0} max={interval ? 120 : 86400} step="1" value={value}
              oninput={e => interval ? seconds = e.currentTarget.valueAsNumber : resume = e.currentTarget.valueAsNumber} />
            {#if value !== (interval ? viewer.interval : viewer.resume)}
              <button type="button" class="accent" disabled={!Number.isInteger(value) || value < (interval ? 1 : 0) || value > (interval ? 120 : 86400)}
                onclick={e => request({ op: interval ? 'interval' : 'resume', seconds: value }, e)}>Set</button>
            {:else}<span class="unit muted">{!interval && !resume ? 'Off' : 'sec'}</span>{/if}
          </div>
        {/each}
      </div>
    {:else if pending}
      <p class="muted" role="status">Loading photo settings…</p>
    {/if}
  </section>

  {#if model && draft}
    {@const saved = model}
    <section class="fetcher" aria-label="Immich Fetcher" aria-busy={pending}>
      <header>
        <div class="grow">
          <h2>Immich Fetcher</h2>
          <p class="muted">{saved.config.num_photos} photos every {saved.config.update_interval_minutes} min{fetcher?.state === 'fetching' ? ' · Fetching' : fetcher?.state === 'error' ? ' · Fetch failed' : ''}</p>
        </div>
        {#if fetcher?.attributes['Last fetch']}
          <small class="times">Last {stamp(fetcher.attributes['Last fetch'])}
            {#if fetcher.attributes['Next fetch']}<span>Next {stamp(fetcher.attributes['Next fetch'])}</span>{/if}
          </small>
        {/if}
        <button type="button" disabled={pending || !!dirty || fetcher?.state === 'fetching'} onclick={e => request({ op: 'refresh' }, e)}>Refresh now</button>
      </header>
      <nav aria-label="Immich settings" inert={pending || unfinished || !!prompt}>
        <button type="button" aria-pressed={page === 'filters'} onclick={() => open('filters')}>
          {#if page === 'edit'}<Icon name="back" />{/if}Filters · {draft.filters.length}
        </button>
        <button type="button" aria-pressed={page === 'preferences'} onclick={() => open('preferences')}>Preferences</button>
        <span class="grow"></span>
        <button type="button" class="add" disabled={draft.filters.length >= 64} onclick={add}>+ Add filter</button>
      </nav>
      {#key page}
        <div class="items" inert={pending || !!prompt} data-testid="photo-content">
          {#if page === 'filters'}
            {#each visibleFilters ?? [] as {filter, i} (i)}
              {@const match = displayed === filter.name}
              <div class="filter" class:match>
                <button type="button" class="edit" data-testid="photo-edit-{i}" onclick={() => open('edit', i)}>
                  <span class="number">{i + 1}</span>
                  <span class="grow">{filter.name || 'New filter'}<small>{types[filter.selection]}</small></span>
                  {#if match}<span class="pill">On display</span>
                  {:else if filter.paused}<small>Paused</small>
                  {:else if saved.empty.includes(filter.name)}<small>Empty</small>{/if}
                  <Icon name="next" />
                </button>
                <button type="button" class="fetch" disabled={!!dirty || fetcher?.state === 'fetching'} aria-label="Fetch {filter.name} now"
                  onclick={e => request({ op: 'fetch', index: i, revision: saved.revision }, e)}>Fetch</button>
              </div>
            {/each}
          {:else if page === 'preferences'}
            <PhotoPreferences partial={value => unfinished = value} config={draft} people={saved.people} change={next => draft = next} />
          {:else if current}
            {@const item = current}
            <div class="tools">
              <button type="button" disabled={!index} onclick={() => move(-1)}>Move up</button>
              <button type="button" disabled={index === draft.filters.length - 1} onclick={() => move(1)}>Move down</button>
              <button type="button" onclick={() => edit({ ...item, paused: !item.paused })}>{item.paused ? 'Resume filter' : 'Pause filter'}</button>
              <button type="button" disabled={draft.filters.length < 2} onclick={() => prompt = 'remove'}>Remove</button>
            </div>
            <PhotoFilter config={draft} filter={item} albums={saved.albums} people={saved.people} aliases={Object.keys(draft.location_aliases)} change={edit} />
          {/if}
        </div>
      {/key}
      {#if prompt}
        <div class="row feedback">
          <p class="grow">{prompt === 'remove' ? 'Remove this filter?' : 'Discard unsaved changes?'}</p>
          <button type="button" onclick={() => prompt = null}>Cancel</button>
          <button type="button" class="accent" onclick={confirm}>{prompt === 'remove' ? 'Remove' : 'Discard'}</button>
        </div>
      {:else if dirty || pending || notice}
        <div class="row feedback" inert={pending}>
          <p class="grow" role="status">{pending ? 'Working…' : failed ? notice : unfinished ? 'Finish adding or clear the fields' : dirty ? 'Unsaved changes' : notice}</p>
          {#if failed}<button type="button" onclick={() => dirty ? prompt = 'reload' : void request()}>Reload</button>{/if}
          {#if dirty}
            <button type="button" onclick={() => { draft = saved.config; failed = unfinished = false; open('filters') }}>Revert</button>
            <button type="button" class="accent" disabled={unfinished} onclick={save}>Save changes</button>
          {/if}
        </div>
      {/if}
    </section>
  {:else if failed}
    <div class="row"><p role="status">{notice}</p><button type="button" onclick={() => request()}>Reload</button></div>
  {/if}
</div>
{/if}

<style>
  .photo-settings {
    --space: clamp(12px, 1.7vh, 20px);
    --tap: clamp(48px, 5vh, 56px);
    display: grid;
    grid-template-columns: minmax(0, 36fr) minmax(0, 64fr);
    grid-template-rows: minmax(0, 1fr);
    flex: 1; min-height: 0; gap: var(--space);
    font: 400 clamp(16px, 1.74vh, 20px)/1.3 var(--font); overflow-wrap: anywhere;
  }
  .viewer-only { grid-template-columns: minmax(0, 1fr); grid-template-rows: minmax(0, 1fr) auto; }
  section {
    display: flex; flex-direction: column; gap: var(--space); min-width: 0;
    padding: var(--space); background: var(--surface); border-radius: var(--card);
    border: 1px solid color-mix(in srgb, var(--line) 66%, transparent);
  }
  header, nav, .row, .tools, .filter { display: flex; align-items: center; gap: 10px; }
  h2 { font: 550 1.36em/1.2 var(--font); letter-spacing: -.02em; }
  small, header p { display: block; color: var(--muted); font: 400 .88em/1.35 var(--font); }
  header p { margin-top: 3px; }
  .times span { display: block; }
  .viewer header small { font-size: .78em; letter-spacing: .09em; text-transform: uppercase; margin-bottom: 4px; }
  .pill { background: var(--selected); color: var(--on-selected); font-weight: 500; font-size: .86em; padding: 6px 12px; border-radius: 40px; }
  .photo-settings :global(button), .photo-settings :global(input), .photo-settings :global(select) {
    min-height: var(--tap); border-radius: var(--control); font: inherit;
    color: var(--ink); background: var(--high); padding: 8px 14px;
  }
  .photo-settings :global(button) {
    display: inline-flex; align-items: center; justify-content: center; gap: 6px;
    font-weight: 500; text-align: center;
  }
  .photo-settings :global(input), .photo-settings :global(select) {
    min-width: 0; width: 100%; border: 1px solid var(--line); background: var(--canvas); accent-color: var(--primary);
  }
  .photo-settings :global(input[type="checkbox"]) { width: 24px; height: 24px; min-height: 24px; }
  .photo-settings :global(button:disabled), .playback[inert] { opacity: .6; }
  .photo-settings button.accent { background: var(--primary); color: var(--on-primary); }
  .photo-settings button[aria-pressed="true"] { background: var(--selected); color: var(--on-selected); }
  .photo-settings :global(svg) { width: 1.25em; height: 1.25em; }
  .playback { display: grid; gap: 9px; }
  .playback input { width: 6em; text-align: center; }
  .playback .unit { width: 3em; font: inherit; }
  .playback .row:first-child { margin-bottom: 6px; }
  .playback .row:first-child button { min-width: 19%; }
  .playback .row:first-child .grow { background: var(--primary); color: var(--on-primary); }
  nav { border-bottom: 1px solid var(--line); padding-bottom: 12px; }
  nav button, .filter button { background: transparent; }
  button.add, button.fetch { color: var(--primary); }
  .items { flex: 1; min-height: 0; overflow-y: auto; overscroll-behavior: contain; container-type: size; padding: 1px 5px 2px 1px; }
  .filter { min-height: calc(100cqh / 7); gap: 4px; border-bottom: 1px solid color-mix(in srgb, var(--line) 53%, transparent); }
  .filter.match { background: var(--high); border-radius: var(--control); border-color: transparent; }
  .filter button.edit { flex: 1; gap: 14px; text-align: left; padding: 10px 6px; }
  .number { width: 2.28em; height: 2.28em; background: var(--high); color: var(--muted); border-radius: 50%; display: grid; place-items: center; font-size: .9em; }
  .match .number { background: var(--primary); color: var(--on-primary); }
  .filter .fetch { border-radius: 0; border-left: 1px solid var(--line); }
  .feedback { border-top: 1px solid var(--line); padding-top: 10px; }
  .tools { flex-wrap: wrap; margin-bottom: var(--space); }
  .tools :last-child { margin-left: auto; }
  @container (height < 460px) { .filter { min-height: calc(100cqh / 4); } }
  @media (max-width: 1000px) {
    .photo-settings { display: flex; flex-direction: column; overflow-y: auto; }
    .photo-frame { min-height: 190px; max-height: 35vh; }
    .fetcher { min-height: min(580px, 82vh); }
    nav, .feedback { flex-wrap: wrap; }
  }
</style>
