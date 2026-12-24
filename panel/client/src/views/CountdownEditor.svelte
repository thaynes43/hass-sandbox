<script lang="ts">
  import { onDestroy, untrack } from 'svelte'
  import {
    changed, cleanDraft, failure, followed, LINE_LIMIT, made, newDraft, previewText, PROMPT_LIMIT, sliders, validDraft,
    type Change, type CountdownStyle, type Draft, type EditorChannel, type EditorRow, type Settings,
  } from '../core/countdown-editor.ts'
  import Icon from '../shell/Icon.svelte'
  import CountdownWords from './CountdownWords.svelte'
  import Photo from './Photo.svelte'
  import { now } from '../shell/runtime.ts'

  let { initial, latest, channel, paused, when, close }: {
    initial: Settings
    /** The first reading of a later session. */
    latest?: Settings
    channel: EditorChannel
    /** Without a session nothing can be sent. What is typed stays, and goes on. */
    paused?: boolean
    /** A target in the words of the sheet. */
    when: (target: string) => string | null
    close: () => void
  } = $props()

  let model = $state.raw(untrack(() => initial))
  let seconds = $state.raw(untrack(() => initial.seconds))
  let draft = $state.raw<Draft>(newDraft())
  let editing = $state.raw(false)
  let selected = $state.raw<string>()
  let confirming = $state.raw(false)
  let busy = $state.raw(false)
  let blocked = $state.raw(false)
  let notice = $state.raw('')
  let checks = $state.raw(0)
  /** The change whose answer has not come. */
  let unsure: Change | undefined
  let mounted = true
  onDestroy(() => { mounted = false })

  const current = $derived(model.rows.find(row => row.key === selected))
  // A locked countdown has nothing to edit. The one thing to do with it is asked at once.
  const asking = $derived(confirming || !!current?.locked)
  const waiting = $derived(editing ? !!current?.generating : model.rows.some(row => row.generating))
  const fixed = $derived(busy || blocked || !!current?.generating)
  const disabled = $derived(fixed || paused)
  const saveable = $derived(validDraft(draft) && (!current || changed(current, draft)))
  // A field that was typed in needs no mark, but the sliders do.
  const unsaved = $derived(editing ? !!current && changed(current, draft) : seconds !== model.seconds)
  const canGenerate = $derived(!!draft.prompt.trim() && validDraft(draft))

  const change = (part: Partial<Draft>) => { draft = { ...draft, ...part } }
  const restyle = (part: Partial<CountdownStyle>) => change({ style: { ...draft.style, ...part } })

  function edit(row?: EditorRow) {
    selected = row?.key
    draft = row ? cleanDraft(row.draft) : newDraft()
    editing = true
    confirming = false
    notice = ''
    checks = 0
  }

  /** What it is called where its title is withheld: its place in the list. The date stands beside it. */
  const named = (row: EditorRow) => row.draft.title || `Countdown ${model.rows.indexOf(row) + 1}`

  function list() {
    editing = false
    confirming = false
    selected = undefined
    seconds = model.seconds
    notice = ''
  }

  // A question ends with the session it was asked in, and so does whatever was on its way.
  $effect(() => {
    void channel
    untrack(() => {
      confirming = busy = false
      if (!unsure) return
      blocked = true
      notice = failure(undefined)
    })
  })

  // The draft goes on, on what the new session has read. That also tells whether a change was made.
  $effect(() => {
    const next = latest
    if (next) untrack(() => {
      const change = unsure
      unsure = undefined
      if (change) {
        blocked = false
        if (made(model, next, change)) {
          model = next
          list()
          notice = done(change)
          return
        }
      }
      if (blocked) return
      if (current?.locked) list()
      if (take(next) && change) notice = current?.generating ? 'Generating image…' : 'Change not confirmed. Check it, then try again.'
    })
  })

  const done = ({ op }: Change) => op === 'interval' ? 'Interval saved.' : op === 'delete' ? 'Countdown removed.' : 'Countdown saved.'

  /** Never silently rebases the user's retained draft onto someone else's edit. */
  function take(next: Settings): boolean {
    const row = current && followed(current, next.rows)
    if (current && !row) {
      blocked = true
      notice = failure(new Error('conflict'))
      return false
    }
    if (seconds === model.seconds) seconds = next.seconds
    selected = row?.key
    model = next
    return true
  }

  async function reload() {
    if (busy || paused) return
    const own = channel
    busy = true
    try {
      const next = await own.read()
      if (own !== channel) return
      model = next
      list()
      checks = 0
      blocked = false
      unsure = undefined
    } catch {
      if (own !== channel) return
      blocked = true
      notice = 'Settings unavailable. Close this view and reopen it when connected.'
    }
    busy = false
  }

  // Image generation can outlast the short relay confirmation. Check just
  // while the publisher reports work, for up to two minutes. Never resubmit.
  $effect(() => {
    if (!waiting || busy || blocked || paused || confirming || checks >= 30) return
    const timer = setTimeout(() => void checkImage(), 4000)
    return () => clearTimeout(timer)
  })

  async function checkImage() {
    if (busy || !waiting || blocked || confirming) return
    const before = model
    const key = selected
    checks++
    try {
      const next = await channel.read()
      if (!mounted || model !== before || selected !== key || busy || confirming) return
      if (!take(next)) return
      const finished = before.rows.filter(old => old.generating && (!key || old.key === key))
        .find(old => !next.rows.find(row => row.key === old.key)?.generating)
      if (finished) {
        const art = next.rows.find(row => row.key === finished.key)?.art
        notice = art && art !== finished.art ? 'New image reported.' : 'No new image was reported.'
      } else if (checks >= 30) {
        notice = 'No image update yet. Reload to check again.'
      }
    } catch {
      // The link may be gone, and the draft must outlive that. A later check or a reload tells.
      if (mounted && model === before && key === selected && !busy && checks >= 30) notice = 'No image update yet. Reload to check again.'
    }
  }

  async function submit(change: Change) {
    if (disabled || (change.op === 'delete' && !asking)) return
    const own = channel
    busy = true
    unsure = change
    confirming = false
    notice = change.op === 'delete' ? 'Deleting…' : change.op === 'generate' ? 'Requesting image…' : 'Saving…'
    try {
      const update = await own.submit(model, change, () => new Promise(resolve => setTimeout(resolve, 1050)))
      if (!mounted || own !== channel) return
      unsure = undefined
      model = update.model
      checks = 0
      if (change.op !== 'generate') list()
      if (update.result === 'started') notice = 'Generating image…'
      else if (update.result === 'image') notice = 'New image reported.'
      else if (update.result === 'savedOnly') notice = 'Countdown saved. Image generation not confirmed.'
      else notice = done(change)
    } catch (error) {
      if (own !== channel) return
      notice = failure(error)
      // Preserve the draft, but require a fresh read after an ambiguous outcome.
      blocked = !(error instanceof Error && error.message === 'rejected')
      if (error instanceof Error && ['rejected', 'conflict', 'busy'].includes(error.message)) unsure = undefined
    }
    busy = false
  }

  function save(generate: boolean) {
    if (!saveable || (generate && !canGenerate)) return
    const clean = cleanDraft(draft)
    if (!selected) void submit({ op: 'add', draft: clean, generate })
    else void submit({ op: 'edit', key: selected, draft: clean })
  }
</script>

<section class="editor" data-testid="countdown-editor" aria-label="Countdown settings" aria-busy={busy}
  data-unsaved={unsaved ? '' : undefined}>
  <div class="toolbar row">
    <h2 class="grow">{!editing ? 'Countdown settings' : asking ? 'Delete countdown' : current ? 'Edit countdown' : 'New countdown'}</h2>
    {#if blocked || checks >= 30 || !editing}
      <button class="chip" type="button" disabled={busy || paused} onclick={reload}>
        {editing ? 'Discard and reload' : 'Reload'}
      </button>
    {/if}
    {#if !editing}
      <button class="chip" type="button" disabled={busy} onclick={close}>Done</button>
      <button class="chip primary" type="button" data-testid="countdown-add" disabled={fixed || !model.canAdd} onclick={() => edit()}>Add countdown</button>
    {:else if !asking}
      <button class="chip" type="button" disabled={busy} onclick={list}>Cancel</button>
      <button class="chip primary" type="button" data-testid="countdown-save" disabled={disabled || !saveable} onclick={() => save(false)}>Save</button>
    {/if}
  </div>
  {#if notice}<p class="banner" class:warn={blocked} role="status">{notice}</p>{/if}

  {#if !editing}
    <div class="items scroll stack">
      <div class="card row interval">
        <label class="grow">Slide interval · {seconds} s
          <input type="range" min="1" max="120" step="1" bind:value={seconds} disabled={fixed} />
        </label>
        <button type="button" class="chip" disabled={disabled || seconds === model.seconds}
          onclick={() => submit({ op: 'interval', seconds })}>Save interval</button>
      </div>
      {#each model.rows as row (row.key)}
        <div class="card row item">
          <button type="button" class="row grow" data-testid="countdown-edit" disabled={busy || blocked || !!row.locked} onclick={() => edit(row)}>
            <span class="thumb">{#if row.art && !row.expired}<Photo revision={row.art} />{:else}<Icon name="countdown" />{/if}</span>
            <span class="grow">
              <span class="title">{named(row)}</span>
              <span class="muted">{when(row.draft.target)}{row.draft.subtitle ? ' · ' + row.draft.subtitle : ''}</span>
            </span>
            <span>{row.generating ? 'Generating…' : row.expired ? 'Expired' : row.remaining}</span>
            <span class="{row.locked ? 'muted' : 'action'}">{row.locked ?? 'Edit'}</span>
          </button>
          <button type="button" class="chip" aria-label="Delete {named(row)}" data-testid="countdown-remove"
            disabled={busy || blocked || row.generating} onclick={() => { edit(row); confirming = true }}><Icon name="trash" /></button>
        </div>
      {:else}
        <p class="card muted">No countdowns configured.</p>
      {/each}
    </div>
  {:else if asking && selected && current}
    <div class="card stack confirm">
      <h2>Delete “{named(current)}” and its image?</h2>
      <p>{current.draft.target ? when(current.draft.target) + ' · ' : ''}This cannot be undone.</p>
      <div class="row">
        <button class="chip" type="button" disabled={busy} onclick={() => { if (current.locked) list(); else confirming = false }}>Keep countdown</button>
        <button class="chip danger" type="button" data-testid="countdown-confirm-delete" disabled={disabled}
          onclick={() => selected && submit({ op: 'delete', key: selected, confirm: true })}>Confirm delete</button>
      </div>
    </div>
  {:else}
    <div class="fields scroll">
      <div class="card stack">
        <label>Title<input type="text" maxlength={LINE_LIMIT} autocomplete="off" bind:value={() => draft.title, title => change({ title })} disabled={fixed} /></label>
        <label>Subtitle<input type="text" maxlength={LINE_LIMIT} autocomplete="off" bind:value={() => draft.subtitle, subtitle => change({ subtitle })} disabled={fixed} /></label>
        <label>Date and time · New York<input type="datetime-local" step="60" bind:value={() => draft.target, target => change({ target })} disabled={fixed} /></label>
        <label>Image prompt<textarea rows="3" maxlength={PROMPT_LIMIT} autocomplete="off" bind:value={() => draft.prompt, prompt => change({ prompt })} disabled={fixed}></textarea></label>
        <div class="row">
          <button type="button" class="chip" data-testid="countdown-generate" disabled={disabled || !canGenerate}
            onclick={() => selected ? submit({ op: 'generate', key: selected, prompt: draft.prompt }) : save(true)}>
            {current?.generating ? 'Generating…' : current ? 'Generate image' : 'Save and generate'}
          </button>
          {#if current}
            <button type="button" class="chip danger" data-testid="countdown-delete" disabled={disabled} onclick={() => confirming = true}>Delete</button>
          {/if}
        </div>
        {#if current}
          <p class="muted">Generation uses the saved title and position. Save to keep prompt changes.</p>
        {/if}
        {#if draft.title.trim() && draft.target && !validDraft(draft)}
          <p class="muted">Check the date and the length of the text.</p>
        {/if}
      </div>
      <div class="card stack">
        <div class="preview" aria-label="Image preview" role="group">
          {#if current?.art && !current.expired}<Photo revision={current.art} />{/if}
          <CountdownWords row={{ title: draft.title, subtitle: draft.subtitle, style: draft.style,
            text: current && current.draft.target === draft.target && current.remaining ? current.remaining : previewText(draft.target, $now) }} />
        </div>
        <div class="controls">
          {#each sliders as [key, title, min, max, unit] (key)}
            <label>{title} · {draft.style[key]}{unit}
              <input type="range" {min} {max} bind:value={() => draft.style[key], value => restyle({ [key]: value })} disabled={fixed} />
            </label>
          {/each}
          <label>Countdown color<input type="color" bind:value={() => draft.style.color, color => restyle({ color })} disabled={fixed} /></label>
          <button type="button" class="chip" aria-pressed={draft.style.shadow} disabled={fixed}
            onclick={() => restyle({ shadow: !draft.style.shadow })}>Shadow {draft.style.shadow ? 'on' : 'off'}</button>
        </div>
      </div>
    </div>
  {/if}
</section>

<style>
  .editor { display: flex; flex-direction: column; gap: 12px; min-height: 0; flex: 1; }
  .toolbar, .banner { flex: none; flex-wrap: wrap; }
  .row { flex-wrap: wrap; }
  .items, .fields { min-height: 0; }
  .item { flex: none; min-height: var(--tap); padding: 10px 20px 10px 10px; overflow-wrap: anywhere; }
  .item > .row { flex-wrap: nowrap; min-width: 0; min-height: var(--tap); }
  .item .grow .grow > span { display: block; }
  .action { color: var(--primary); }
  .interval { flex: none; padding-block: 12px; }
  .card .chip { background: var(--high); }
  .card .danger { background: var(--error); color: var(--on-error); }
  .chip:disabled { opacity: 0.64; }
  .confirm { max-width: 760px; overflow-wrap: anywhere; }
  .fields, .controls { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: var(--gap); align-items: start; }
  .controls { align-items: end; }
  label, .muted { font: var(--detail); }
  input, textarea {
    display: block;
    width: 100%;
    min-width: 0;
    min-height: 48px;
    margin: 4px 0 0;
    border: 1px solid var(--line);
    border-radius: var(--control);
    background: var(--canvas);
    color: var(--ink);
    font: var(--body);
    padding: 6px 12px;
    accent-color: var(--primary);
  }
  input[type='range'] { margin: 0; padding: 0; touch-action: pan-y; }
  textarea { resize: vertical; }
  /* The Home card, in its own shape. */
  .preview {
    display: grid;
    grid-template: 100% / 100%;
    container-type: size;
    aspect-ratio: 460 / 269;
    background: var(--high);
    border-radius: var(--inner);
    overflow: hidden;
  }
  .preview > :global(*) { grid-area: 1 / 1; height: 100%; }
  .thumb { display: grid; flex: none; place-items: center; width: 96px; height: 56px; overflow: hidden; border-radius: var(--inner); background: var(--high); color: var(--muted); }
  .thumb :global(.art) { height: 100%; }
  .thumb > :global(svg) { width: 26px; height: 26px; }
  @media (max-width: 900px) {
    .fields { grid-template-columns: minmax(0, 1fr); }
  }
</style>
