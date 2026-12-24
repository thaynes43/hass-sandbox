<script lang="ts">
  /* global HTMLTextAreaElement, HTMLInputElement, Event */
  import { tick, untrack } from 'svelte'
  import {
    artCleared, explain, hasArt, inLibrary, QUICK, reading, settle, showsAuto, showsSent, SLOW, unread,
    type Ask, type BoardItem, type BoardKind, type BoardPick, type BoardRead,
  } from '../core/board-actions.ts'
  import type { Model } from '../core/protocol.ts'
  import { BLANK, CHARACTERS, layoutText, MAX_TEXT, minutesOf, SWATCHES } from '../core/board-text.ts'
  import BoardDraw from './BoardDraw.svelte'
  import BoardFrame from './BoardFrame.svelte'
  import BoardLibrary from './BoardLibrary.svelte'
  import BoardSchedule from './BoardSchedule.svelte'
  import BoardTap from './BoardTap.svelte'

  // Everything that writes to the board. It is mounted from the first reading on, also while the connection is away,
  // and each change is one request followed by readings. Every session brings another `first`,
  // and until then the changes are `paused`.
  let { ask, first, tab, offline, paused, now, source, go }: { ask: Ask; first: BoardRead; tab: string; offline: boolean; paused?: boolean; now: number; source?: string; go?: (tab: string) => void } = $props()
  let read = $derived(first)
  let busy = $state.raw('')
  let busyTab = $state.raw('')
  let note = $state.raw<{ text: string; bad: boolean; tab: string } | undefined>()
  const visibleNote = $derived(note?.tab === tab ? note : undefined)
  const titles: Record<string, string> = { message: 'Message', art: 'Artwork', ai: 'AI', library: 'Library', schedule: 'Automations' }
  let open = true
  $effect(() => () => { open = false })
  const locked = $derived(offline || paused || !!busy)

  let text = $state.raw('')
  let border = $state.raw('')
  // The live values that were put in the message, by name, and the minutes between new ones. Without minutes they come once.
  let values = $state.raw<ReadonlyMap<string, string>>(new Map())
  let every = $state.raw<number | null>(5)
  let rows = $state.raw<BoardPick['rows']>()
  let field = $state.raw<HTMLTextAreaElement>()
  let art = $state.raw(BLANK)
  let color = $state.raw('a')
  let picked = $state.raw<BoardItem | undefined>()
  let subject = $state.raw('')
  let time = $state.raw('30')
  let stay = $state.raw(false)
  // What each tab saves its draft as. `open` is another object each time the form is opened. `old` is the saved item
  // that a tab changes instead of making a new one, and the draft its cells became there, if it has any to change.
  // Words are laid out anew, so until somebody changes them the item's own cells stand.
  interface Form { name: string; by: string; rating: number; open?: object; old?: { item: BoardItem; category: BoardKind; cells: string | false } }
  const blank: Form = { name: '', by: 'Guest', rating: 3 }
  let forms = $state.raw<Record<string, Form>>({})
  const form = $derived(forms[tab] ?? blank)
  const mine = $derived(form.old)
  let undo = $state.raw<{ tab: string; art: string; text: string; border: string; every: number | null; form: Form } | undefined>()

  const minutes = $derived(minutesOf(time))
  const layout = $derived(layoutText(text, border, values))
  // Sent with the cells of every tab: only a message can have live values.
  const live = $derived(tab === 'message' && layout.live ? { live: { text, every } } : undefined)
  const draft = $derived(tab === 'message' ? mine?.cells === layout.frame && !live ? mine.item.frame : layout.frame : tab === 'art' ? art : tab === 'ai' ? read.art?.frame : picked?.frame)
  const empty = $derived(tab === 'message' ? !text.trim() : !draft || draft === BLANK && !(tab === 'library' && picked?.live))
  const ready = $derived(!empty && !!minutes && !(tab === 'message' && layout.over))
  async function refresh() {
    const next = await reading(ask)
    // A change in progress brings its own later reading.
    if (open && next && !busy) read = next
  }
  const lengths = [5, 10, 30, 60, 240]
  function fill(what: Partial<Form>, of = tab) {
    forms = { ...forms, [of]: { ...forms[of] ?? blank, ...what } }
  }
  function pick(item: BoardItem | undefined) {
    picked = item
    untrack(() => fill({ open: undefined }, 'library'))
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
    note = outcome.done ? { text: done, bad: false, tab: origin } : { text: explain(outcome.code, body.op, body.live), bad: true, tab: origin }
    return outcome.done
  }

  const landed = $derived(read.board.sleeping ? 'Accepted. It shows when the board wakes, if its time has not ended.' : 'The controller is now showing it.')

  function send() {
    const { rev } = read.board
    if (tab === 'library' && picked?.live) {
      void run('Sending…', { op: 'send_saved', rev, item: picked.item, minutes }, showsSent(read), landed)
    } else if (draft) {
      // The board fills in live values itself, so what it shows can differ from the preview.
      void run('Sending…', { op: 'send', rev, frame: draft, minutes, stay, ...live }, showsSent(read, live ? undefined : draft), landed)
    }
  }
  async function save() {
    const { by, rating, open, old } = form
    const origin = tab
    const category = old?.category ?? (tab === 'message' ? 'message' : 'art')
    const wanted = { name: form.name.trim(), by, rating }
    // Other live values can stand in the same cells.
    const frame = old && (!old.cells || !live && !old.item.live && draft === old.item.frame) ? null : draft ?? null
    if (await run('Saving…', { ...old ? { op: 'edit', item: old.item.item } : { op: 'save', category }, frame, name: wanted.name, creator: by, rating, ...live },
      inLibrary(ask, wanted, category, frame, true, live), old ? 'Library item changed.' : 'Saved to the library.')) {
      // The item has other cells now, so an earlier draft of it becomes one of its own.
      if (old && undo?.form.old === old) undo = { ...undo, form: blank }
      // Only the form that was saved is closed. Another one may have been opened there since.
      if (old ? forms[origin].old !== old : forms[origin].open !== open) return
      fill({ name: '', open: undefined, old: undefined }, origin)
      if (picked?.item === old?.item.item) picked = undefined
    }
  }
  /** Remember a draft before it is replaced. Undo swaps, so pressing it twice loses nothing. */
  function keep(of: string) {
    undo = { tab: of, art, text, border, every, form: forms[of] ?? blank }
  }
  function restore() {
    const was = undo
    if (!was) return
    const other = mine
    keep(tab)
    // Another item has another name. For the same one, what somebody typed there stays.
    if (was.form.old !== other) forms = { ...forms, [tab]: was.form }
    if (tab === 'art') art = was.art
    else ({ text, border, every } = was)
  }
  function wipe() {
    keep(tab)
    if (tab === 'art') art = BLANK
    else text = ''
  }
  function write(before: string, after: string) {
    text = before + after
    void tick().then(() => field?.setSelectionRange(before.length, before.length))
  }
  /** A live value is deleted whole: without its last bracket its name goes too. */
  function type(next: string) {
    const at = field!.selectionStart
    const name = next.length < text.length && /\[([^[\]\n]+)$/.exec(next.slice(0, at))
    if (name && values.has(name[1])) write(next.slice(0, name.index), next.slice(at))
    else text = next
  }
  /** One step of the picker. The gateway makes the lists, and puts a reading in the text where the cursor is. */
  async function choose(key: string) {
    const at = field!.selectionStart
    const was = text
    try {
      const step = await ask({ op: 'readings', key, before: was.slice(0, at), after: was.slice(at) }) as BoardPick
      if (step.rows) rows = step.rows
      // Somebody typed on meanwhile: it goes in where the cursor is now.
      else if (text !== was) await choose(key)
      else {
        keep('message')
        values = new Map([...values, ...step.values])
        write(step.before, step.after)
      }
    } catch (error) {
      note = { text: unread(error), bad: true, tab: 'message' }
    }
  }
  function pace({ currentTarget: box }: Event & { currentTarget: HTMLInputElement }) {
    every = +box.value ? Math.min(60, Math.max(1, Math.round(+box.value))) : null
    box.value = `${every ?? ''}`
  }
  /**
   * Open a copy for editing: words in Message, anything with colours inside it in Artwork. With `change`
   * it is no copy: saving changes the item. Of one that cannot be drawn only the name, creator and rating can.
   */
  function reuse({ frame }: { frame: string | null }, category: BoardKind, item?: BoardItem, change?: boolean) {
    const cells = !!frame
    const next = !cells ? tab : item?.words ? 'message' : 'art'
    if (cells) keep(next)
    if (item?.live) {
      every = item.live.every
      values = new Map([...values, ...item.live.values])
    }
    const old = item && change ? { item, category, cells: cells && (item.words ? layoutText(item.words.text, item.words.border, values).frame : frame) } : undefined
    fill({ ...item && { by: item.by, rating: item.rating }, name: old ? old.item.name : '', open: old && {}, old }, next)
    if (!cells) return
    if (item?.words) ({ text, border } = item.words)
    else art = frame
    note = { text: item?.live?.note ?? `${change ? '' : 'Copied. '}Undo restores the earlier draft.`, bad: false, tab: next }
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
  <section class="card stack compose" data-testid="board-compose">
    <div class="stack body" data-testid="board-preview">
      {#if tab === 'art'}
        <BoardDraw frame={art} {color} change={(next, first) => { if (first) keep('art'); art = next }} />
      {:else if draft}
        <BoardFrame frame={draft} />
      {:else if tab === 'library' && !picked}
        <p class="muted">Choose a saved message or artwork</p>
      {:else}
        <p class="muted">{tab === 'ai' && read.art ? 'That picture could not be drawn. Try other words.' : 'Nothing to preview'}</p>
      {/if}
    </div>
    {#if saved}<p class="muted">{saved.note}</p>{/if}
    <div class="choices" role="group" aria-label="Time on the board" data-testid="board-timing">
      {#each lengths as value (value)}
        <button type="button" class="chip" aria-pressed={minutes === value} onclick={() => time = value + ''}>{value < 60 ? value + ' min' : value / 60 + ' h'}</button>
      {/each}
      <p class="choices"><input class="time" type="text" inputmode="numeric" maxlength="4" aria-label="Minutes on the board" bind:value={time} /> min</p>
      {#if !saved}
        <button type="button" class="chip" role="switch" aria-checked={stay} onclick={() => stay = !stay}>Then stay until replaced</button>
      {/if}
    </div>
    {#if !minutes}<p class="fail" role="status">Use 1 to 1440 minutes</p>{/if}
    {#if read.board.sleeping}<p class="warn">The board is asleep. It will not change until it wakes.</p>{/if}
    {#if read.board.manual}<p class="warn">A message sent by hand is showing. Yours keeps its start time, so it can end early.</p>{/if}
    {#if form.open}
      <div class="choices">
        {#if mine}
          <p class="grow">Changes “{mine.item.name}” in the library</p>
          {#if mine.cells}<button type="button" class="chip" onclick={() => fill({ name: '', old: undefined })}>Save as new</button>{/if}
        {/if}
        <input class="grow" type="text" maxlength="100" placeholder="Name" aria-label="Name in the library" bind:value={() => form.name, name => fill({ name })} />
        <div class="choices" role="group" aria-label="Creator">
          {#each read.creators as who (who)}<button type="button" class="chip" aria-pressed={form.by === who} onclick={() => fill({ by: who })}>{who}</button>{/each}
        </div>
        <div class="choices" role="group" aria-label="Rating">
          {#each [0, 1, 2, 3, 4, 5] as star (star)}<button type="button" class="chip" aria-pressed={form.rating === star} onclick={() => fill({ rating: star })}>{star} ★</button>{/each}
        </div>
        <BoardTap text={mine ? 'Change library item' : 'Save to library'} act={save} disabled={locked || !form.name.trim() || mine?.cells !== false && !ready} />
      </div>
    {/if}
    <div class="stack foot">
      {@render feedback()}
      <div class="choices">
        <BoardTap text="Send to board" main act={send} disabled={locked || !ready} />
        {#if tab !== 'library' && read.can('library')}
          <button type="button" class="chip" disabled={!ready} aria-expanded={!!form.open} onclick={() => fill({ open: form.open ? undefined : {} })}>Save…</button>
        {/if}
        {#if tab === 'ai' && read.art}
          {@const { token, frame } = read.art}
          {#if frame}<button type="button" class="chip" onclick={() => reuse({ frame }, 'art')}>Copy to Artwork</button>{/if}
          <BoardTap text="Discard" confirm="Discard it?" disabled={locked || !read.can('art')} act={() => run('Discarding…', { op: 'art_clear', art: token }, artCleared, 'Discarded.')} />
        {/if}
      </div>
    </div>
  </section>
{/snippet}

<!-- Words, a drawing and a form need no typing: they can be copied, put in by a button or tapped. -->
<div class="studio" hidden={!tab} data-testid="board-studio" data-unsaved={text || art !== BLANK || Object.values(forms).some(form => form.open) ? '' : undefined}>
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
          {#if tab === 'message'}<button type="button" class="chip" aria-expanded={!!rows} onclick={() => rows ? rows = undefined : choose('')}>Live value</button>{/if}
        </div>
      {/if}
      {#if tab === 'message'}
        <textarea rows={rows ? 2 : 5} maxlength={MAX_TEXT} placeholder="Type a message" aria-label="Message" data-testid="board-text" bind:this={field} bind:value={() => text, type}></textarea>
        {#if layout.over}<p class="fail" role="status">Lines that do not fit: {layout.over}</p>{/if}
        {#if layout.missing.length}<p class="warn" role="status">Not on the board, left blank: {layout.missing.join(' ')}</p>{/if}
        {#if live}
          <p class="choices">New values every <input class="time" type="text" inputmode="numeric" maxlength="2" aria-label="Minutes between new values" value={every} onchange={pace} /> min <span class="muted">Empty: only when it is sent</span></p>
        {/if}
        {#if rows}
          <div class="keys rows" data-testid="board-readings">
            {#each rows as [key, name, value] (key)}<button type="button" onclick={() => choose(key)}>{name}<span>{value}</span></button>{/each}
          </div>
        {:else}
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
        <BoardLibrary {ask} {read} {locked} {picked} {run} {pick} reuse={(item, category, change) => reuse(item, category, item, change)} />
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
  .body > :global(:is(.vb, .draw)) { width: min(100%, 100cqh * 2.1346); }
  input.time { width: 76px; }
  .choices > .grow { flex-basis: 200px; }
  .keys { display: grid; grid-template-columns: repeat(auto-fill, minmax(var(--key, 48px), 1fr)); gap: 4px; }
  .rows { --key: 136px; }
  .rows > button { min-height: 52px; padding: 6px 12px; border-radius: var(--control); background: var(--high); font: 400 16px/20px var(--font); }
  .rows span { display: block; font-weight: 600; }
  .swatch { display: grid; flex: 1; grid-template: 1fr / 1fr; place-content: stretch; gap: 10px; width: 48px; min-height: 48px; padding: 5px;
    border: 1px solid var(--line); border-radius: var(--control); background: var(--canvas); }
  .swatch > span { width: 100%; height: 100%; margin: 0; transform: none; border-radius: 6px; }
  .swatch[aria-pressed='true'] { outline: 3px solid var(--primary); outline-offset: -3px; }
  textarea { resize: none; }
  .told { grid-column: 1 / -1; }
  .foot { gap: inherit; }
  /* The form of a saved item just fits a low screen. What makes it taller scrolls, and the keys stay where they are. */
  @media (min-width: 861px) and (max-height: 800px) {
    .compose { scroll-padding-bottom: 90px; }
    .compose > .body { min-height: 100px; }
    .foot { flex-flow: row wrap-reverse; align-items: center; position: sticky; bottom: -14px; margin: -8px 0 -14px; padding: 8px 0 14px; background: var(--surface); }
    .foot > .told { order: 1; flex: 1 1 300px; }
  }
  @media (max-width: 860px) { .studio { grid-template: auto / 1fr; overflow-y: auto; } .studio > :global(.card), .compose > .body { flex: none; overflow: visible; } .compose > .body { container-type: normal; } .body > :global(:is(.vb, .draw)) { width: 100%; } }
</style>
