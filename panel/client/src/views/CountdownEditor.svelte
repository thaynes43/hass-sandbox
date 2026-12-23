<script lang="ts">
  import { onDestroy, untrack } from 'svelte'
  import {
    changed, cleanDraft, failure, newDraft, PROMPT_LIMIT, sliders, validDraft,
    type Change, type CountdownStyle, type Draft, type EditorChannel, type EditorRow, type Settings,
  } from '../core/countdown-editor.ts'
  import Photo from './Photo.svelte'

  let { initial, channel, close }: {
    initial: Settings
    channel: EditorChannel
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
  let mounted = true
  onDestroy(() => { mounted = false })

  const current = $derived(model.rows.find(row => row.key === selected))
  const waiting = $derived(editing ? !!current?.generating : model.rows.some(row => row.generating))
  const disabled = $derived(busy || blocked || !!current?.generating)
  const saveable = $derived(validDraft(draft) && (!current || changed(current, draft)))
  const canGenerate = $derived(!!draft.prompt.trim() && validDraft(draft))

  const change = (part: Partial<Draft>) => { draft = { ...draft, ...part } }
  const restyle = (part: Partial<CountdownStyle>) => change({ style: { ...draft.style, ...part } })

  function edit(row?: EditorRow) {
    if (row?.promptTooLong) return
    selected = row?.key
    draft = row ? cleanDraft(row.draft) : newDraft()
    editing = true
    confirming = false
    notice = ''
    checks = 0
  }

  function list() {
    editing = false
    confirming = false
    selected = undefined
    seconds = model.seconds
    notice = ''
  }

  async function reload() {
    if (busy) return
    busy = true
    try {
      model = await channel.read()
      list()
      checks = 0
      blocked = false
    } catch {
      blocked = true
      notice = 'Settings unavailable. Close this view and reopen it when connected.'
    } finally {
      busy = false
    }
  }

  // Image generation can outlast the short relay confirmation. Check just
  // while the publisher reports work, for up to two minutes. Never resubmit.
  $effect(() => {
    if (!waiting || busy || blocked || confirming || checks >= 30) return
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
      if (current) {
        const row = next.rows.find(item => item.key === key)
        // Never silently rebase the user's retained draft onto someone else's edit.
        if (!row || row.promptTooLong || changed(current, row.draft)) {
          blocked = true
          notice = failure(new Error('conflict'))
          return
        }
      }
      const finished = before.rows.filter(old => old.generating && (!key || old.key === key))
        .find(old => !next.rows.find(row => row.key === old.key)?.generating)
      if (finished) {
        const art = next.rows.find(row => row.key === finished.key)?.art
        notice = art && art !== finished.art ? 'New image reported.' : 'No new image was reported.'
      } else if (checks >= 30) {
        notice = 'No image update yet. Reload to check again.'
      }
      if (seconds === before.seconds) seconds = next.seconds
      model = next
    } catch {
      if (mounted && model === before && key === selected && !busy) {
        blocked = true
        notice = 'Could not check the image. Reload to check its status.'
      }
    }
  }

  async function submit(change: Change) {
    if (disabled || (change.op === 'delete' && !confirming)) return
    busy = true
    confirming = false
    notice = change.op === 'delete' ? 'Deleting…' : change.op === 'generate' ? 'Requesting image…' : 'Saving…'
    try {
      const update = await channel.submit(model, change, () => new Promise(resolve => setTimeout(resolve, 1050)))
      if (!mounted) return
      model = update.model
      checks = 0
      if (change.op !== 'generate') list()
      if (update.result === 'started') notice = 'Generating image…'
      else if (update.result === 'image') notice = 'New image reported.'
      else if (update.result === 'savedOnly') notice = 'Countdown saved. Image generation not confirmed.'
      else if (change.op === 'interval') notice = 'Interval saved. Rotation may keep its previous pace.'
      else notice = change.op === 'delete' ? 'Countdown removed.' : 'Countdown saved.'
    } catch (error) {
      notice = failure(error)
      // Preserve the draft, but require a fresh read after an ambiguous outcome.
      blocked = !(error instanceof Error && error.message === 'rejected')
    } finally {
      busy = false
    }
  }

  function save(generate: boolean) {
    if (!saveable || (generate && !canGenerate)) return
    const clean = cleanDraft(draft)
    if (!selected) void submit({ op: 'add', draft: clean, generate })
    else void submit({ op: 'edit', key: selected, draft: clean })
  }
</script>

<section class="editor" data-testid="countdown-editor" aria-label="Countdown settings" aria-busy={busy}>
  <div class="toolbar row">
    <h2 class="grow">{editing ? current ? 'Edit countdown' : 'New countdown' : 'Countdown settings'}</h2>
    {#if blocked || checks >= 30 || !editing}
      <button class="chip" type="button" disabled={busy} onclick={reload}>
        {editing ? 'Discard and reload' : 'Reload'}
      </button>
    {/if}
    {#if !editing}
      <button class="chip" type="button" disabled={busy} onclick={close}>Done</button>
      <button class="chip primary" type="button" data-testid="countdown-add" disabled={disabled || !model.canAdd} onclick={() => edit()}>Add countdown</button>
    {:else if !confirming}
      <button class="chip" type="button" disabled={busy} onclick={list}>Cancel</button>
      <button class="chip primary" type="button" data-testid="countdown-save" disabled={disabled || !saveable} onclick={() => save(false)}>Save</button>
    {/if}
  </div>
  {#if notice}<p class="banner" class:warn={blocked} role="status">{notice}</p>{/if}

  {#if !editing}
    <div class="items scroll stack">
      <div class="card row interval">
        <label class="grow">Slide interval · {seconds} s
          <input type="range" min="1" max="120" step="1" bind:value={seconds} disabled={disabled} />
        </label>
        <button type="button" class="chip" disabled={disabled || seconds === model.seconds}
          onclick={() => submit({ op: 'interval', seconds })}>Save interval</button>
      </div>
      {#each model.rows as row (row.key)}
        <button type="button" class="card row item" data-testid="countdown-edit" disabled={busy || blocked || row.promptTooLong} onclick={() => edit(row)}>
          <span class="grow">
            <span class="title">{row.draft.title}</span>
            <span class="muted">{row.draft.target.replace('T', ' ')}{row.draft.subtitle ? ' · ' + row.draft.subtitle : ''}</span>
          </span>
          <span>{row.generating ? 'Generating…' : row.expired ? 'Expired' : row.remaining}</span>
          <span class="action">{row.promptTooLong ? 'Prompt too long to edit here' : 'Edit'}</span>
        </button>
      {:else}
        <p class="card muted">No countdowns configured.</p>
      {/each}
    </div>
  {:else if confirming && selected && current}
    <div class="card stack confirm">
      <h2>Delete “{current.draft.title}” and its image?</h2>
      <p>{current.draft.target.replace('T', ' ')} · This cannot be undone.</p>
      <div class="row">
        <button class="chip" type="button" onclick={() => confirming = false}>Keep countdown</button>
        <button class="chip danger" type="button" data-testid="countdown-confirm-delete" disabled={disabled}
          onclick={() => selected && submit({ op: 'delete', key: selected, confirm: true })}>Confirm delete</button>
      </div>
    </div>
  {:else}
    <div class="fields scroll">
      <div class="card stack">
        <label>Title<input type="text" maxlength="80" autocomplete="off" bind:value={() => draft.title, title => change({ title })} disabled={disabled} /></label>
        <label>Subtitle<input type="text" maxlength="120" autocomplete="off" bind:value={() => draft.subtitle, subtitle => change({ subtitle })} disabled={disabled} /></label>
        <label>Date and time · New York<input type="datetime-local" step="60" bind:value={() => draft.target, target => change({ target })} disabled={disabled} /></label>
        <label>Image prompt<textarea rows="3" maxlength={PROMPT_LIMIT} autocomplete="off" bind:value={() => draft.prompt, prompt => change({ prompt })} disabled={disabled}></textarea></label>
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
          <p class="muted">Check the date and use plain text without links.</p>
        {/if}
      </div>
      <div class="card stack">
        <div class="preview" aria-label="Image preview" role="group">
          {#if current?.art && !current.expired}<Photo art revision={current.art} />{/if}
          <div class="caption" style:top={draft.style.titlePosition + '%'} style:font-size={draft.style.titleSize + 'px'}>
            {draft.title}
            {#if draft.subtitle}<span>{draft.subtitle}</span>{/if}
          </div>
          <div class="caption" class:shadow={draft.style.shadow} style:top={draft.style.position + '%'}
            style:font-size={draft.style.size + 'px'} style:color={draft.style.color}>
            {current && current.draft.target === draft.target && current.remaining ? current.remaining : draft.target.replace('T', ' ')}
          </div>
        </div>
        <div class="controls">
          {#each sliders as [key, title, min, max, unit] (key)}
            <label>{title} · {draft.style[key]}{unit}
              <input type="range" {min} {max} bind:value={() => draft.style[key], value => restyle({ [key]: value })} disabled={disabled} />
            </label>
          {/each}
          <label>Countdown color<input type="color" bind:value={() => draft.style.color, color => restyle({ color })} disabled={disabled} /></label>
          <button type="button" class="chip" aria-pressed={draft.style.shadow} disabled={disabled}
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
  .item { flex: none; min-height: var(--tap); padding: 14px 20px; overflow-wrap: anywhere; }
  .item .grow span { display: block; }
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
  .preview {
    position: relative;
    aspect-ratio: 16 / 9;
    background: var(--canvas);
    border-radius: var(--control);
    overflow: hidden;
  }
  .preview :global(.art) { width: 100%; height: 100%; object-fit: cover; }
  .caption { position: absolute; width: 100%; transform: translateY(-50%); text-align: center; overflow-wrap: anywhere; font-weight: 600; line-height: 1.1; }
  .caption:first-of-type, .shadow { text-shadow: 0 2px 6px #000, 1px 1px 3px #000; }
  .caption:first-of-type { color: white; }
  .caption span { display: block; font-size: 0.75em; }
  @media (max-width: 900px) {
    .fields { grid-template-columns: minmax(0, 1fr); }
  }
</style>
