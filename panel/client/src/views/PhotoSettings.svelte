<script lang="ts">
  import { onMount, untrack } from 'svelte'
  import { holds, type Keys } from '../core/first-read.ts'
  import { messages, photoSettings, same, type Settings, type Command, type Filter, type Config } from '../core/photo-settings.ts'
  import type { Entry } from '../core/view-model.ts'
  import { detail, session, themeOpen } from '../shell/runtime.ts'
  import Icon from '../shell/Icon.svelte'
  import FirstRead from './FirstRead.svelte'
  import PhotoGlance from './PhotoGlance.svelte'
  import PhotoFilter from './PhotoFilter.svelte'
  import PhotoPreferences from './PhotoPreferences.svelte'

  let { entries, keys, visible, show }: {
    entries: readonly Entry[]
    /** Of the session. What is typed here outlives it, and is sent only with the keys of the next one. */
    keys: Keys
    visible: boolean; show: (value: boolean) => void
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
  // The place a reader chose, until the frame reports it or fails to.
  let goal = $state.raw(0)
  let missed = $state.raw(false)
  const abort = new globalThis.AbortController()
  const live = session.state
  // Whether this session has answered. Until then nothing can be sent.
  let fresh = $derived((void keys, false))
  const paused = $derived(!fresh || !holds(keys, $live))
  // The change that waits for its answer. When its session ends, nobody knows whether it was made.
  let sent: Command['op'] | undefined
  const frame = $derived(entries.find(entry => entry.photoRevision))
  const dirty = $derived(unfinished || (model && draft && model.config !== draft && JSON.stringify(model.config) !== JSON.stringify(draft)))
  const fetcher = $derived(entries.find(entry => ['idle', 'fetching', 'error'].includes(entry.state ?? '')))
  const current = $derived(draft?.filters[index])
  const displayed = $derived(frame?.photoFilter ?? model?.config.filters[model.active]?.name)
  const visibleFilters = $derived(draft?.filters.map((filter, i) => ({ filter, i }))
    .sort((a, b) => Number(b.filter.name === displayed) - Number(a.filter.name === displayed)))
  const rail = $derived(frame?.photoRail)
  const last = $derived(fetcher?.lastFetch)
  // A fetch can end while the sheet is open. What it used is then read again, and nothing else changes.
  $effect(() => {
    const own = keys
    if (!last || !fresh || untrack(() => model?.fetched.at) === last) return
    photoSettings(own.epoch, abort.signal).then(next => { if (next && model && own === keys) model = { ...model, fetched: next.fetched } }, () => {})
  })
  const types = { all_photos: 'All photos', search: 'Search', album: 'Album' }

  // What was asked ends with its session.
  let asked = untrack(() => keys)
  $effect(() => {
    if (keys === asked) return
    asked = keys
    untrack(() => {
      pending = false
      prompt = null
      if (!model) void request()
    })
  })

  /** What the frame says at the start of another session. It never replaces what was typed here. */
  async function read() {
    const own = keys
    const next = await photoSettings(own.epoch, abort.signal)
    if (own !== keys || !model || !draft) return
    if (!next) throw new Error('unavailable', { cause: 403 })
    const before = model.viewer
    const kept = same(next.config, draft)
    const unsure = sent
    sent = undefined
    fresh = true
    failed = !!dirty && !kept && next.revision !== model.revision
    if (failed) {
      notice = messages[unsure === 'save' ? 504 : 409]
      return
    }
    if (kept || !dirty) {
      if (!kept) open('filters')
      draft = next.config
    }
    if (seconds === before.interval) seconds = next.viewer.interval
    if (resume === before.resume) resume = next.viewer.resume
    model = next
    notice = unsure === 'save' && kept ? 'Saved' : unsure === 'fetch' || unsure === 'refresh' ? 'Fetch not confirmed' : ''
  }

  // Closing the sheet drops the editor and its private data, and so does a display that only looks now.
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

  function jump(event: globalThis.Event & { currentTarget: globalThis.HTMLSelectElement }) {
    const photo = frame?.photoRevision
    if (!event.isTrusted || !photo) return
    goal = event.currentTarget.selectedIndex + 1
    missed = false
    const place = goal
    const answer = (done: boolean) => {
      missed = !done
      // The answer can come just before the published state.
      if (done) setTimeout(() => { goal = 0 }, 1000)
      else goal = 0
    }
    const own = keys
    import('../core/photo-play.ts').then(play => play.askPhoto({ op: 'jump', photo, place }, () => own === keys ? own.epoch : undefined, answer), () => answer(false))
  }

  function open(next: typeof page, at = 0) {
    page = next
    index = at
    prompt = null
    if (!failed) notice = ''
  }

  async function request(body?: Command, event?: globalThis.Event) {
    if (pending || abort.signal.aborted || (body && (paused || !event?.isTrusted || document.hidden || $themeOpen))) return
    const own = keys
    pending = true
    prompt = null
    sent = body?.op
    try {
      const result = await photoSettings(own.epoch, abort.signal, body)
      if (abort.signal.aborted || own !== keys) return
      fresh = true
      sent = undefined
      // Keep the live FactCards and their single frame mounted through admission.
      show(!!result)
      failed = false
      notice = ''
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
      if (abort.signal.aborted || own !== keys) return
      if (!model) show(false)
      // A clear answer other than a late one: nothing was changed.
      if (error instanceof Error && error.cause && error.cause !== 504) sent = undefined
      failed = true
      notice = error instanceof Error && !(error instanceof TypeError) && !(error instanceof SyntaxError)
        ? error.message : 'Photo settings are unavailable. Reload to check the frame.'
    } finally {
      if (own === keys) pending = false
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

{#key keys}
  {#if model && !fresh}
    <FirstRead what="photo settings" {read} back={keys.back} refused={() => {
      model = draft = null
      failed = false
      show(false)
    }} />
  {/if}
{/key}
{#if visible && model && draft}
  {@const viewer = model.viewer}
  {@const saved = model}
  <div class="photo-settings" data-testid="photo-settings"
    data-unsaved={dirty || seconds !== viewer.interval || resume !== viewer.resume ? '' : undefined}>
    <section class="viewer card" aria-label="Photo frame">
      <header>
        <div class="grow">
          <small>Photo frame</small>
          <h2>{displayed || 'Current photo'}</h2>
        </div>
        {#if frame}<span class="pill tint">{frame.state === 'paused' ? 'Paused' : 'Playing'}</span>{/if}
      </header>
      {#if frame}<PhotoGlance entry={frame} />{:else}<p class="muted grow">No photo available</p>{/if}
      {#if rail && rail.of > 1}
        <div class="row">
          <label for="photo-place" class="grow" role="status">{missed ? 'No answer from the frame. Try again.' : 'Show photo'}</label>
          <select id="photo-place" value={goal || rail.place} disabled={paused} onchange={jump}>
            {#each { length: rail.of }, i (i)}<option value={i + 1}>{i + 1} of {rail.of}</option>{/each}
          </select>
        </div>
      {/if}
      <div inert={pending || !!dirty} class="playback">
        {#each ['interval', 'resume'] as key (key)}
          {@const interval = key === 'interval'}
          {@const value = interval ? seconds : resume}
          <div class="row">
            <label for="photo-{key}" class="grow">{interval ? 'Change photo every' : 'Resume after pause'}</label>
            <input id="photo-{key}" type="number" min={interval ? 1 : 0} max={interval ? 120 : 86400} step="1" value={value}
              oninput={e => interval ? seconds = e.currentTarget.valueAsNumber : resume = e.currentTarget.valueAsNumber} />
            {#if value !== (interval ? viewer.interval : viewer.resume)}
              <button type="button" class="accent" disabled={paused || !Number.isInteger(value) || value < (interval ? 1 : 0) || value > (interval ? 120 : 86400)}
                onclick={e => request({ op: interval ? 'interval' : 'resume', seconds: value }, e)}>Set</button>
            {:else}<span class="unit muted">{!interval && !resume ? 'Off' : 'sec'}</span>{/if}
          </div>
        {/each}
      </div>
    </section>

    <section class="fetcher card" aria-label="Immich Fetcher" aria-busy={pending}>
      <header>
        <div class="grow">
          <h2>Immich Fetcher</h2>
          <p class="muted">{saved.config.num_photos} photos every {saved.config.update_interval_minutes} min{fetcher?.state === 'fetching' ? ' · Fetching' : fetcher?.state === 'error' ? ' · Fetch failed' : ''}</p>
          {#if saved.fetched.at === last && saved.fetched.text}<p class="muted">Last fetch: {saved.fetched.text}</p>{/if}
        </div>
        {#if last}
          <small class="times">Last {stamp(last)}
            {#if fetcher?.nextFetch}<span>Next {stamp(fetcher.nextFetch)}</span>{/if}
          </small>
        {/if}
        <button type="button" disabled={pending || paused || !!dirty || fetcher?.state === 'fetching'} onclick={e => request({ op: 'refresh' }, e)}>Refresh now</button>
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
                  {#if match}<span class="pill tint">On display</span>
                  {:else if filter.paused}<small>Paused</small>
                  {:else if saved.empty.includes(filter.name)}<small>Empty</small>{/if}
                  <Icon name="next" />
                </button>
                <button type="button" class="fetch" disabled={paused || !!dirty || fetcher?.state === 'fetching'} aria-label="Fetch {filter.name} now"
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
          {#if failed}<button type="button" disabled={paused} onclick={() => dirty ? prompt = 'reload' : void request()}>Reload</button>{/if}
          {#if dirty}
            <button type="button" onclick={() => { draft = saved.config; failed = unfinished = false; open('filters') }}>Revert</button>
            <button type="button" class="accent" disabled={paused || unfinished} onclick={save}>Save changes</button>
          {/if}
        </div>
      {/if}
    </section>
  </div>
{:else if failed}
  <div class="line">
    <p class="grow" role="status">{notice}</p>
    <button type="button" class="chip" disabled={pending} onclick={() => request()}>Reload</button>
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
  section {
    display: flex; flex-direction: column; gap: var(--space); padding: var(--space);
    border: 1px solid color-mix(in srgb, var(--line) 66%, transparent);
  }
  header, nav, .row, .tools, .filter { display: flex; align-items: center; gap: 10px; }
  h2 { font: 550 1.36em/1.2 var(--font); letter-spacing: -.02em; }
  .photo-settings :global(small), header p { display: block; color: var(--muted); font: 400 .88em/1.35 var(--font); }
  header p { margin-top: 3px; }
  .times span { display: block; }
  .viewer header small { font-size: .78em; letter-spacing: .09em; text-transform: uppercase; margin-bottom: 4px; }
  .pill { font-weight: 500; font-size: .86em; padding: 6px 12px; border-radius: 40px; }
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
  .photo-settings :global(:is([aria-pressed='true'], .tint)) { background: var(--selected); color: var(--on-selected); }
  .photo-settings :global([aria-pressed='true']) { box-shadow: inset 0 0 0 2px var(--primary); }
  .photo-settings :global(svg) { width: 1.25em; height: 1.25em; }
  .playback { display: grid; gap: 9px; }
  .viewer select { width: auto; }
  .playback input { width: 6em; text-align: center; }
  .playback .unit { width: 3em; font: inherit; }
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
    .viewer { height: 62vh; flex: none; }
    .fetcher { min-height: min(580px, 82vh); }
    nav, .feedback { flex-wrap: wrap; }
  }
</style>
