<script lang="ts">
  import {
    artCleared, explain, hasArt, QUICK, reading, settle, showsAuto, showsSent, SLOW, type Ask, type BoardItem, type BoardRead,
  } from '../core/board-actions.ts'
  import type { Model } from '../core/protocol.ts'
  import { BLANK, isFrame, layoutText, MAX_TEXT, SWATCHES } from '../core/board-text.ts'
  import BoardDraw from './BoardDraw.svelte'
  import BoardFrame from './BoardFrame.svelte'
  import BoardLibrary from './BoardLibrary.svelte'
  import BoardSchedule from './BoardSchedule.svelte'
  import BoardTap from './BoardTap.svelte'

  // Everything that writes to the board. It is mounted only with a live session and a first reading,
  // and each change is one request followed by readings.
  let { ask, first, tab, offline, now, source, go }: { ask: Ask; first: BoardRead; tab: string; offline: boolean; now: number; source?: string; go?: (tab: string) => void } = $props()
  // svelte-ignore state_referenced_locally
  let read = $state.raw(first)
  let busy = $state.raw('')
  let note = $state.raw<{ text: string; bad: boolean } | undefined>()
  let open = true
  $effect(() => () => { open = false })
  const locked = $derived(offline || !!busy)

  let text = $state('')
  let border = $state.raw('')
  let art = $state.raw(BLANK)
  let color = $state.raw('a')
  let picked = $state.raw<BoardItem | undefined>()
  let subject = $state('')
  let minutes = $state.raw(30)
  let stay = $state.raw(false)
  let name = $state('')
  let naming = $state.raw(false)

  const layout = $derived(layoutText(text, border))
  const draft = $derived(tab === 'message' ? layout.frame : tab === 'art' ? art : tab === 'ai' ? read.art?.frame : picked?.frame)
  const empty = $derived(tab === 'message' ? !text.trim() : !draft || draft === BLANK && !(tab === 'library' && picked?.live))
  const ready = $derived(!empty && !(tab === 'message' && layout.over))
  const kind = $derived(tab === 'message' ? 'message' : 'art')
  async function refresh() {
    const next = await reading(ask)
    // A change in progress brings its own later reading.
    if (open && next && !busy) read = next
  }
  const lengths = [[5, '5 min'], [10, '10 min'], [30, '30 min'], [60, '1 hour'], [240, '4 hours']] as const

  $effect(() => {
    void tab
    naming = false
    note = undefined
  })
  // Read again for each tab and whenever the live reading names another source, so the warnings
  // and the revision a send is checked against are for the board as it is now.
  $effect(() => {
    void source
    if (tab) void refresh()
  })

  async function run(what: string, body: Model, seen: (read: BoardRead) => boolean | Promise<boolean>, done: string, waits = QUICK) {
    if (locked) return false
    busy = what
    note = undefined
    const outcome = await settle(ask, body, seen, waits, () => open)
    if (!open) return false
    if (outcome.read) read = outcome.read
    busy = ''
    note = outcome.done ? { text: done, bad: false } : { text: explain(outcome.code), bad: true }
    return outcome.done
  }

  const landed = $derived(read.board.sleeping ? 'Accepted. The board shows it when it wakes, if its time has not ended.' : 'The controller is now showing it.')

  function send() {
    const { rev } = read.board
    if (tab === 'library' && picked?.live) {
      void run('Sending…', { op: 'send_saved', rev, item: picked.item, minutes }, showsSent(read), landed)
    } else if (isFrame(draft)) {
      void run('Sending…', { op: 'send', rev, frame: draft, minutes, stay }, showsSent(read, draft), landed)
    }
  }
  async function save() {
    const count = read.library?.[kind] ?? 0
    if (await run('Saving…', { op: 'save', frame: draft, name: name.trim(), category: kind, rating: 3 },
      ({ library }) => (library?.[kind] ?? 0) > count, 'Saved to the library.')) {
      naming = false
      name = ''
    }
  }
  function copy(frame: string) {
    art = frame
    note = { text: 'Copied to Artwork.', bad: false }
  }
  const picture = () => run('Drawing… this can take a minute', { op: 'art', art: read.art?.token ?? null, subject: subject.trim() }, hasArt(read), 'The picture is ready to check.', SLOW)
  const compose = () => run('Writing… this can take a minute', { op: 'message', rev: read.board.rev }, showsAuto(read, 'ai-message'), landed, SLOW)
</script>

{#snippet swatches(value: string, pick: (code: string) => void, blank: string)}
  <div class="choices">
    <button type="button" class="chip" aria-pressed={!value.trim()} onclick={() => pick(blank)}>{blank ? 'Erase' : 'None'}</button>
    {#each SWATCHES as [code, title] (code)}
      <button type="button" class="swatch vb" aria-label={title} aria-pressed={value === code} onclick={() => pick(code)}><span data-color={code}></span></button>
    {/each}
  </div>
{/snippet}

{#snippet composer()}
  <section class="card stack compose" data-testid="board-compose">
    <h2>{tab === 'art' ? 'Draw here' : picked?.live && tab === 'library' ? 'Saved preview' : 'Preview'}</h2>
    {#if tab === 'art'}
      <BoardDraw frame={art} {color} change={next => art = next} />
    {:else if draft}
      <BoardFrame frame={draft} />
    {:else}
      <p class="muted">{tab === 'ai' ? read.art ? 'That picture could not be drawn. Try other words.' : 'No picture yet' : picked ? 'This item has a character the preview cannot show' : 'Choose an item'}</p>
    {/if}
    {#if picked?.live && tab === 'library'}<p class="muted">Live values are filled in when it is sent, so the board can differ from this preview.</p>{/if}
    <div class="choices" role="group" aria-label="Time on the board">
      {#each lengths as [value, label] (value)}
        <button type="button" class="chip" aria-pressed={minutes === value} onclick={() => minutes = value}>{label}</button>
      {/each}
    </div>
    {#if !(tab === 'library' && picked?.live)}
      <div class="choices" role="group" aria-label="When the time ends">
        <button type="button" class="chip" aria-pressed={!stay} onclick={() => stay = false}>Then leave the board</button>
        <button type="button" class="chip" aria-pressed={stay} onclick={() => stay = true}>Stay until replaced</button>
      </div>
    {/if}
    {#if read.board.sleeping}<p class="warn">The board is asleep. It will not change until it wakes.</p>{/if}
    {#if read.board.manual}<p class="warn">A message sent by hand is showing. The next one keeps its start time, so a short time can end at once.</p>{/if}
    <div class="choices">
      <BoardTap main act={send} disabled={locked || !ready}>Send to board</BoardTap>
      {#if tab !== 'library' && read.can('library')}
        <button type="button" class="chip" disabled={!ready} aria-expanded={naming} onclick={() => naming = !naming}>Save…</button>
      {/if}
      {#if tab === 'ai' && read.art}
        {@const { token, frame } = read.art}
        {#if frame}<button type="button" class="chip" onclick={() => copy(frame)}>Copy to Artwork</button>{/if}
        <BoardTap confirm="Discard it?" disabled={locked || !read.can('art')} act={() => run('Discarding…', { op: 'art_clear', art: token }, artCleared, 'Discarded.')}>Discard</BoardTap>
      {/if}
      {#if tab === 'library' && picked?.frame}
        {@const { frame } = picked}
        <button type="button" class="chip" onclick={() => copy(frame)}>Copy to Artwork</button>
      {/if}
    </div>
    {#if naming}
      <div class="choices">
        <input class="grow" type="text" maxlength="40" placeholder="Name" aria-label="Name in the library" bind:value={name} />
        <BoardTap act={save} disabled={locked || !ready || !name.trim()}>Save to library</BoardTap>
      </div>
    {/if}
  </section>
{/snippet}

<div class="studio" class:wide={tab === 'schedule'} aria-busy={!!busy} data-testid="board-studio">
  {#if tab === 'schedule'}
    <BoardSchedule {read} {now} {locked} {run} />
  {:else}
    {@render composer()}
    <section class="card stack side">
      {#if tab === 'message'}
        <h2>Message</h2>
        <textarea rows="6" maxlength={MAX_TEXT} placeholder="Type a message" aria-label="Message" data-testid="board-text" bind:value={text}></textarea>
        {#if layout.over}<p class="fail" role="status">Too long by {layout.over} {layout.over === 1 ? 'line' : 'lines'}</p>{/if}
        {#if layout.missing.length}<p class="warn" role="status">Not on the board, left blank: {layout.missing.join(' ')}</p>{/if}
        <p class="muted">Border</p>
        {@render swatches(border, code => border = code, '')}
      {:else if tab === 'art'}
        <h2>Colour</h2>
        {@render swatches(color, code => color = code, ' ')}
        <BoardTap confirm="Clear the drawing?" disabled={art === BLANK} act={() => art = BLANK}>Clear drawing</BoardTap>
      {:else if tab === 'ai'}
        {#if read.can('art')}
          <h2>Picture</h2>
          <input type="text" maxlength="120" placeholder="What should it show?" aria-label="Picture subject" bind:value={subject} />
          <BoardTap disabled={locked || !subject.trim()} act={picture}>{read.art ? 'Make another picture' : 'Make a picture'}</BoardTap>
          <p class="muted">You see it here first. Nothing goes to the board until you send it.</p>
        {/if}
        {#if read.can('message')}
          <h2>Message</h2>
          <BoardTap confirm="Replace the board now?" disabled={locked} act={compose}>Write and show a message</BoardTap>
          <p class="muted">There is no preview. It goes straight to the board.</p>
        {/if}
      {:else}
        <BoardLibrary {ask} {read} {locked} {picked} {run} pick={item => picked = item} />
      {/if}
    </section>
  {/if}
</div>
<div class="told-row" role="status" data-testid="board-note">
  {#if busy}<p class="muted">{busy}</p>
  {:else if note}<p class:warn={note.bad} class:tint={!note.bad}>{note.text}</p>
    {#if note.bad}<button type="button" class="chip" disabled={locked} onclick={refresh}>Check again</button>{/if}
  {:else if offline}<p class="warn">Offline. Changes are paused.</p>{/if}
</div>

<style>
  /* Shared by every Board editor below: compact text, 48px touch targets, one look for each control. */
  .studio { flex: 1; display: grid; grid-template: minmax(0, 1fr) / minmax(0, 1.45fr) minmax(340px, 1fr); gap: var(--gap); min-height: 0; }
  .studio.wide { grid-template-columns: minmax(0, 1fr); }
  .studio > :global(.card) { padding: 14px; gap: 10px; overflow-y: auto; touch-action: pan-y; }
  .studio > :global(.card > *) { flex: none; }
  .studio :global(h2) { font: 600 17px/22px var(--font); }
  .studio :global(p), .studio :global(label), .studio :global(.muted) { font: 400 15px/20px var(--font); }
  .studio :global(.choices), .told-row { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
  .studio :global(.chip), .told-row .chip { min-width: 48px; min-height: 48px; padding: 0 14px; font: 500 16px/20px var(--font); }
  .studio :global(.chip:not(.primary, .tint, .fail)) { background: var(--high); }
  .studio :global([aria-pressed='true']), .studio :global([aria-checked='true']), .studio :global([aria-expanded='true']) { background: var(--selected); color: var(--on-selected); }
  .studio :global(:disabled) { opacity: 0.55; }
  .studio :global(input), textarea { width: 100%; min-height: 48px; padding: 8px 12px; border: 1px solid var(--line); border-radius: var(--control); background: var(--canvas); color: var(--ink); font: 400 17px/24px var(--font); }
  .studio :global(.warn), .studio :global(.fail:not(.chip)), .told-row p { padding: 6px 12px; border-radius: var(--control); }
  .swatch { display: grid; grid-template: 1fr / 1fr; place-content: stretch; width: 48px; min-width: 48px; min-height: 48px; padding: 5px; border-radius: var(--control); }
  .swatch > span { width: 100%; height: 100%; border-radius: 6px; }
  .swatch[aria-pressed='true'] { outline: 3px solid var(--primary); outline-offset: -3px; }
  textarea { resize: none; }
  .told-row { min-height: 48px; font: 400 15px/20px var(--font); }
  @media (max-width: 860px) { .studio { grid-template: auto / 1fr; overflow-y: auto; } .studio > :global(.card) { overflow: visible; } }
</style>
