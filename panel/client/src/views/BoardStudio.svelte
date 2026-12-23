<script lang="ts">
  /* global HTMLTextAreaElement */
  import { tick, untrack } from 'svelte'
  import {
    artCleared, explain, hasArt, inLibrary, QUICK, reading, settle, showsAuto, showsSent, SLOW,
    type Ask, type BoardItem, type BoardKind, type BoardLive, type BoardRead,
  } from '../core/board-actions.ts'
  import type { Model } from '../core/protocol.ts'
  import { BLANK, borderOf, CHARACTERS, dropMark, frameText, isFrame, layoutText, MAX_TEXT, minutesOf, putMark, SWATCHES, type Values } from '../core/board-text.ts'
  import BoardDraw from './BoardDraw.svelte'
  import BoardFrame from './BoardFrame.svelte'
  import BoardLibrary from './BoardLibrary.svelte'
  import BoardReadings from './BoardReadings.svelte'
  import BoardSchedule from './BoardSchedule.svelte'
  import BoardTap from './BoardTap.svelte'

  // Everything that writes to the board. It is mounted only with a live session and a first reading,
  // and each change is one request followed by readings.
  let { ask, first, tab, offline, now, source, go }: { ask: Ask; first: BoardRead; tab: string; offline: boolean; now: number; source?: string; go?: (tab: string) => void } = $props()
  // svelte-ignore state_referenced_locally
  let read = $state.raw(first)
  let busy = $state.raw('')
  let busyTab = $state.raw('')
  let note = $state.raw<{ text: string; bad: boolean; tab: string } | undefined>()
  const visibleNote = $derived(note?.tab === tab ? note : undefined)
  const titles: Record<string, string> = { message: 'Message', art: 'Artwork', ai: 'AI', library: 'Library', schedule: 'Automations' }
  let open = true
  $effect(() => () => { open = false })
  const locked = $derived(offline || !!busy)

  let text = $state.raw('')
  let border = $state.raw('')
  // The live values of the message: what each name shows, the minutes between new ones, and the saved item the text is from.
  let values = $state.raw<Values>(new Map())
  let every = $state.raw('5')
  let of = $state.raw<string | null>(null)
  let picking = $state.raw(false)
  let field = $state.raw<HTMLTextAreaElement>()
  let art = $state.raw(BLANK)
  let color = $state.raw('a')
  let picked = $state.raw<BoardItem | undefined>()
  // The text of a picked item with live values: undefined until it is read, null when it cannot be.
  let told = $state.raw<BoardLive | null | undefined>()
  let subject = $state.raw('')
  let time = $state.raw('30')
  let stay = $state.raw(false)
  let name = $state.raw('')
  let by = $state.raw('Guest')
  let rating = $state.raw(3)
  let naming = $state.raw('')
  // The saved item a tab changes instead of making a new one.
  let editing = $state.raw<{ tab: string; item: BoardItem; category: BoardKind; cells: boolean } | undefined>()
  const mine = $derived(editing?.tab === tab ? editing : undefined)
  let undo = $state.raw<{ tab: string; art: string; text: string; border: string; every: string; of: string | null; editing: typeof editing } | undefined>()

  const minutes = $derived(minutesOf(time))
  const layout = $derived(layoutText(text, border, values))
  // 0 is no number of minutes that can be used, null is never.
  const often = $derived(every.trim() ? +every > 60 ? 0 : minutesOf(every) : null)
  const live = $derived(layout.live ? { text: layout.live, every: often, of } : null)
  const draft = $derived(tab === 'message' ? layout.frame : tab === 'art' ? art : tab === 'ai' ? read.art?.frame
    : picked && told ? layoutText(told.text, borderOf(picked.frame), new Map(told.values)).frame : picked?.frame)
  const empty = $derived(tab === 'message' ? !text.trim() : !draft || draft === BLANK && !(tab === 'library' && picked?.live))
  const ready = $derived(!empty && !!minutes && !(tab === 'message' && (layout.over || live && often === 0)))
  async function refresh() {
    const next = await reading(ask)
    // A change in progress brings its own later reading.
    if (open && next && !busy) read = next
  }
  const lengths = [5, 10, 30, 60, 240]
  function pick(item: BoardItem | undefined) {
    picked = item
    told = undefined
    if (item?.live) void ask({ op: 'value', item: item.item }).then(value => value as BoardLive, () => null).then(value => { if (picked === item) told = value })
    if (untrack(() => naming) === 'library') naming = ''
  }

  // Keep feedback with its originating tab, including when a request finishes elsewhere.
  $effect(() => {
    if (tab !== 'library') pick(undefined)
  })
  // Read again for each tab and whenever the live reading names another source, so the warnings
  // and the revision a send is checked against are for the board as it is now.
  $effect(() => {
    void source
    if (tab) void refresh()
  })

  async function run(what: string, body: Model, seen: (read: BoardRead) => boolean | Promise<boolean>, done: string, waits = QUICK) {
    if (locked) return false
    const origin = tab
    busyTab = origin
    busy = what
    note = undefined
    const outcome = await settle(ask, body, seen, waits, () => open)
    if (!open) return false
    if (outcome.read) read = outcome.read
    busy = ''
    note = outcome.done ? { text: done, bad: false, tab: origin } : { text: explain(outcome.code, body.op), bad: true, tab: origin }
    return outcome.done
  }

  const landed = $derived(read.board.sleeping ? 'Accepted. It shows when the board wakes, if its time has not ended.' : 'The controller is now showing it.')

  function send() {
    const { rev } = read.board
    if (tab === 'library' && picked?.live) {
      void run('Sending…', { op: 'send_saved', rev, item: picked.item, minutes }, showsSent(read), landed)
    } else if (isFrame(draft)) {
      // The board fills in live values itself, so what it shows can differ from the preview.
      void run('Sending…', { op: 'send', rev, frame: draft, minutes, stay, live: tab === 'message' ? live : null }, showsSent(read, tab === 'message' && live ? undefined : draft), landed)
    }
  }
  async function save() {
    const old = mine
    const category = old?.category ?? (tab === 'message' ? 'message' : 'art')
    const wanted = { name: name.trim(), by, rating }
    const frame = old && !old.cells ? null : draft ?? null
    const more = frame === null ? {} : { live: tab === 'message' ? live : null }
    if (await run('Saving…', { ...old ? { op: 'edit', item: old.item.item } : { op: 'save', category }, frame, name: wanted.name, creator: wanted.by, rating, ...more },
      inLibrary(ask, wanted, category, frame, true, more, item => { if (more.live) of = item }), old ? 'Library item changed.' : 'Saved to the library.')) {
      naming = name = ''
      editing = picked = undefined
    }
  }
  /** Remember a draft before it is replaced. Undo swaps, so pressing it twice loses nothing. */
  function keep(where: string) {
    undo = { tab: where, art, text, border, every, of, editing }
  }
  function restore() {
    const was = undo
    if (!was) return
    keep(tab)
    editing = was.editing
    if (tab === 'art') art = was.art
    else ({ text, border, every, of } = was)
  }
  function wipe() {
    keep(tab)
    if (tab === 'art') art = BLANK
    else text = ''
  }
  function write([next, at]: [string, number]) {
    text = next
    void tick().then(() => field?.setSelectionRange(at, at))
  }
  function type(next: string) {
    const rest = dropMark(text, next, field?.selectionStart ?? 0, values)
    if (rest) write(rest)
    else text = next
  }
  /** Put a live value where the cursor is, and close the list, so the line and its minutes show. */
  function insert(name: string, value: string) {
    keep('message')
    values = new Map(values).set(name, value)
    write(putMark(text, field?.selectionStart ?? text.length, name))
    picking = false
  }
  /**
   * Open a copy for editing: words in Message, anything with colours inside it in Artwork. With `change`
   * it is no copy: saving changes the item. Of one whose live values could not be read only the name, creator and rating can.
   */
  function reuse({ frame }: { frame: string | null }, category: BoardKind, item?: BoardItem, change?: boolean) {
    const from = item?.live ? told : undefined
    const cells = !!from || !!frame && !item?.live
    const words = from ? { text: from.text, border: borderOf(frame) } : cells && category === 'message' ? frameText(frame!) : undefined
    const next = !cells ? tab : words ? 'message' : 'art'
    if (cells) keep(next)
    if (item) ({ name, by, rating } = item)
    if (!change) name = ''
    editing = item && change ? { tab: next, item, category, cells } : undefined
    naming = change ? next : ''
    if (!cells) return
    if (words) {
      ({ text, border } = words)
      of = from ? item!.item : null
      if (from) {
        values = new Map([...values, ...from.values])
        every = `${from.every ?? ''}`
      }
    } else art = frame!
    note = { text: 'Copied. Undo restores the earlier draft.', bad: false, tab: next }
    go?.(next)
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

{#snippet feedback()}
  {#if busy || visibleNote || offline}
    <div class="choices told" role="status" data-testid="board-note">
      {#if busy}<p>{busyTab !== tab ? (titles[busyTab] ?? 'Board') + ': ' : ''}{busy}</p>
      {:else if visibleNote}<p class:warn={visibleNote.bad} class:tint={!visibleNote.bad}>{visibleNote.text}</p>
        {#if visibleNote.bad}<button type="button" class="chip" disabled={locked} onclick={refresh}>Check again</button>{/if}
      {:else if offline}<p class="warn">Offline. Changes are paused.</p>{/if}
    </div>
  {/if}
{/snippet}

{#snippet composer()}
  {@const saved = tab === 'library' && picked?.live}
  {@const unread = tab === 'message' ? live && [...values].some(([name, value]) => value === null && live.text.includes(`[${name}]`)) : saved && told?.values.some(([, value]) => value === null)}
  <section class="card stack compose" data-testid="board-compose">
    <div class="stack body" data-testid="board-preview">
      {#if tab === 'art'}
        <BoardDraw frame={art} {color} change={(next, first) => { if (first) keep('art'); art = next }} />
      {:else if draft}
        <BoardFrame frame={draft} />
      {:else if tab === 'library' && !picked}
        <div class="empty-preview">
          <h2>Choose a saved message or artwork</h2>
          <p class="muted">Select an item in the library to preview it here, choose its time, and send it to the board.</p>
        </div>
      {:else}
        <p class="muted">{tab === 'ai' && read.art ? 'That picture could not be drawn. Try other words.' : 'Nothing to preview'}</p>
      {/if}
    </div>
    {#if saved}<p class="muted">Live values are filled in when it is sent{told?.every ? `, and again every ${told.every} min` : ''}.</p>{/if}
    {#if unread}<p class="muted">??? cannot be read here. The board fills it in.</p>{/if}
    <div class="stack timing" data-testid="board-timing">
      <div class="choices durations" role="group" aria-label="Time on the board">
        {#each lengths as value (value)}
          <button type="button" class="chip" aria-pressed={minutes === value} onclick={() => time = value + ''}>{value < 60 ? value + ' min' : value / 60 + ' h'}</button>
        {/each}
        <span class="custom-time"><input class="time" type="text" inputmode="numeric" maxlength="4" aria-label="Minutes on the board" bind:value={time} /> min</span>
      </div>
      {#if !saved}
        <button type="button" class="chip stay" role="switch" aria-checked={stay} onclick={() => stay = !stay}>Then stay until replaced</button>
      {/if}
    </div>
    {#if !minutes}<p class="fail" role="status">Use 1 to 1440 minutes</p>{/if}
    {#if read.board.sleeping}<p class="warn">The board is asleep. It will not change until it wakes.</p>{/if}
    {#if read.board.manual}<p class="warn">A message sent by hand is showing. Yours keeps its start time, so it can end early.</p>{/if}
    {#if naming === tab}
      <div class="choices">
        {#if mine}
          <p class="grow">Changes “{mine.item.name}” in the library</p>
          {#if mine.cells}<button type="button" class="chip" onclick={() => { editing = undefined; name = '' }}>Save as new</button>{/if}
        {/if}
        <input class="grow" type="text" maxlength="100" placeholder="Name" aria-label="Name in the library" bind:value={name} />
        <div class="choices" role="group" aria-label="Creator">
          {#each read.creators as who (who)}<button type="button" class="chip" aria-pressed={by === who} onclick={() => by = who}>{who}</button>{/each}
        </div>
        <div class="choices" role="group" aria-label="Rating">
          {#each [0, 1, 2, 3, 4, 5] as star (star)}<button type="button" class="chip" aria-pressed={rating === star} onclick={() => rating = star}>{star} ★</button>{/each}
        </div>
        <BoardTap text={mine ? 'Change library item' : 'Save to library'} act={save} disabled={locked || !name.trim() || mine?.cells !== false && !ready} />
      </div>
    {/if}
    {@render feedback()}
    <div class="choices">
      <BoardTap text="Send to board" main act={send} disabled={locked || !ready} />
      {#if tab !== 'library' && read.can('library')}
        <button type="button" class="chip" disabled={!ready} aria-expanded={naming === tab} onclick={() => naming = naming === tab ? '' : tab}>Save…</button>
      {/if}
      {#if tab === 'ai' && read.art}
        {@const { token, frame } = read.art}
        {#if frame}<button type="button" class="chip" onclick={() => reuse({ frame }, 'art')}>Copy to Artwork</button>{/if}
        <BoardTap text="Discard" confirm="Discard it?" disabled={locked || !read.can('art')} act={() => run('Discarding…', { op: 'art_clear', art: token }, artCleared, 'Discarded.')} />
      {/if}
    </div>
  </section>
{/snippet}

<div class="studio" hidden={!tab} data-testid="board-studio">
  {#if tab === 'schedule'}
    <BoardSchedule {read} {now} {locked} {run} />
    {@render feedback()}
  {:else}
    {@render composer()}
    <section class="card stack side">
      {#if tab === 'message' || tab === 'art'}
        <div class="choices">
          <button type="button" class="chip" disabled={undo?.tab !== tab} onclick={restore}>Undo</button>
          <button type="button" class="chip" disabled={empty} onclick={wipe}>Clear</button>
          {#if tab === 'message'}<button type="button" class="chip" aria-expanded={picking} onclick={() => picking = !picking}>Live value</button>{/if}
        </div>
      {/if}
      {#if tab === 'message'}
        <textarea rows={picking ? 2 : 5} maxlength={MAX_TEXT} placeholder="Type a message" aria-label="Message" data-testid="board-text" bind:this={field} bind:value={() => text, type}></textarea>
        {#if layout.over}<p class="fail" role="status">Lines that do not fit: {layout.over}</p>{/if}
        {#if layout.missing.length}<p class="warn" role="status">Not on the board, left blank: {layout.missing.join(' ')}</p>{/if}
        {#if picking}<BoardReadings {ask} pick={insert} />
        {:else}
          {#if live}
            <div class="choices">
              <span class="custom-time">New values every <input class="time" type="text" inputmode="numeric" maxlength="2" aria-label="Minutes between new values" bind:value={every} /> min</span>
              <button type="button" class="chip" aria-pressed={often === null} onclick={() => every = every.trim() ? '' : '5'}>Only when sent</button>
            </div>
            {#if often === 0}<p class="fail" role="status">Use 1 to 60 minutes</p>{/if}
          {/if}
          <p class="muted">Border</p>
          {@render swatches(border, code => border = code, '')}
        {/if}
      {:else if tab === 'art'}
        {@render swatches(color, code => color = code, ' ')}
        <div class="keys" role="group" aria-label="Characters">
          {#each CHARACTERS as key (key)}
            <button type="button" class="chip" aria-pressed={color === key} onclick={() => color = key}>{key}</button>
          {/each}
        </div>
      {:else if tab === 'ai'}
        {#if read.can('art')}
          <h2>Picture</h2>
          <input type="text" maxlength="120" placeholder="What should it show?" aria-label="Picture subject" bind:value={subject} />
          <BoardTap text={read.art ? 'Make another picture' : 'Make a picture'} disabled={locked || !subject.trim()} act={picture} />
          <p class="muted">Nothing goes to the board until you send it.</p>
        {/if}
        {#if read.can('message')}
          <h2>Message</h2>
          <BoardTap text="Write and show a message" confirm="Replace the board now?" disabled={locked} act={compose} />
          <p class="muted">There is no preview. It goes straight to the board.</p>
        {/if}
      {:else if tab === 'library'}
        <BoardLibrary {ask} {read} {locked} {picked} {told} {run} {pick} reuse={(item, category, change) => reuse(item, category, item, change)} />
      {/if}
    </section>
  {/if}
</div>

<style>
  /* Text, chips and notices are styled once for the whole popup, in BoardDetail. */
  .studio { flex: 1; display: grid; grid-template: minmax(0, 1fr) / minmax(0, 1.45fr) minmax(340px, 1fr); gap: 8px var(--gap); min-height: 0; }
  .studio[hidden] { display: none; }
  .studio > :global(.card) { overflow-y: auto; touch-action: pan-y; }
  .studio > :global(.card > *) { flex: none; }
  .studio :global(:is(input, select)), textarea { width: 100%; min-height: 48px; padding: 8px 12px; border: 1px solid var(--line); border-radius: var(--control); background: var(--canvas); color: var(--ink); font: 400 17px/24px var(--font); }
  .compose > .body { flex: 1 1 0; min-height: 120px; display: grid; place-items: center; container-type: size; }
  /* Fit the portrait tiles to the available preview height; controls keep their full touch size. */
  .body > :global(.vb), .body > :global(.draw) { width: min(100%, 100cqh * 2.1346); }
  .timing { gap: 8px; }
  .custom-time { display: flex; align-items: center; gap: 8px; }
  .custom-time > .time { width: 76px; }
  .stay { align-self: flex-start; }
  .empty-preview { max-width: 380px; display: grid; gap: 10px; text-align: center; }
  .choices > .grow { flex-basis: 200px; }
  .keys { display: grid; grid-template-columns: repeat(auto-fill, minmax(48px, 1fr)); gap: 4px; }
  .swatch { display: grid; grid-template: 1fr / 1fr; place-content: stretch; width: 48px; min-height: 48px; padding: 5px; border-radius: var(--control); }
  .swatch > span { width: 100%; height: 100%; margin: 0; transform: none; border-radius: 6px; }
  .swatch[aria-pressed='true'] { outline: 3px solid var(--primary); outline-offset: -3px; }
  textarea { resize: none; }
  .told { grid-column: 1 / -1; }
  @media (max-width: 860px) { .studio { grid-template: auto / 1fr; overflow-y: auto; } .studio > :global(.card), .compose > .body { flex: none; overflow: visible; } .compose > .body { container-type: normal; } .body > :global(.vb), .body > :global(.draw) { width: 100%; } }
</style>
