<script module lang="ts">
  import type { AiKind, BoardIdeas, BoardMade } from '../core/board-actions.ts'

  /** What was last asked of AI here. It outlives the popup, so a child can leave and find the answer later. `on`: it is what the preview shows. `old`: what it shows until another one is there. */
  interface Wish { id: string; idea: string; on: boolean; made?: BoardMade; old?: BoardMade; sent?: boolean }
  let wishes = $state.raw<Partial<Record<AiKind, Wish>>>({})
  let had: BoardIdeas | undefined
  const SPARK = 'M10 3l2 6 6 2-6 2-2 6-2-6-6-2 6-2ZM19 3v5m-2.5-2.5h5'
</script>

<script lang="ts">
  /* global HTMLTextAreaElement, HTMLInputElement, Event, setInterval, clearInterval */
  import { tick, untrack } from 'svelte'
  import {
    answered, explain, failure, inLibrary, keptIdea, QUICK, reading, settle, showsSent, stuck, unread,
    type Ask, type BoardItem, type BoardKind, type BoardPick, type BoardRead, type Seen,
  } from '../core/board-actions.ts'
  import type { Model } from '../core/protocol.ts'
  import { ending } from '../core/opening.ts'
  import { BLANK, CHARACTERS, layoutText, MAX_TEXT, minutesOf, SWATCHES } from '../core/board-text.ts'
  import Icon from '../shell/Icon.svelte'
  import BoardDraw from './BoardDraw.svelte'
  import BoardFrame from './BoardFrame.svelte'
  import BoardLibrary from './BoardLibrary.svelte'
  import BoardSchedule from './BoardSchedule.svelte'
  import BoardTap from './BoardTap.svelte'

  // Everything that writes to the board. It is mounted from the first reading on, also while the connection is away,
  // and each change is one request followed by readings. Every session brings another `first`,
  // and until then the changes are `paused`.
  let { ask, first, tab, offline, paused, now, source, waits, shown, blank: why, go }: {
    ask: Ask; first: BoardRead; tab: string; offline: boolean; paused?: boolean; now: number; go?: (tab: string) => void
    /** What the wall shows: from whom, why it does not hang there yet, its cells, and why it has none. */
    source?: string; waits?: string; shown?: string; blank?: string
  } = $props()
  let read = $derived(first)
  const start = untrack(() => first)
  let busy = $state.raw('')
  let busyTab = $state.raw('')
  // Of a send: `of` is the draft, and what is changed after that is not on the board. `rev` is what the board showed at the end.
  let note = $state.raw<{ text: string; bad: boolean; tab: string; of?: string; no?: boolean; rev?: string } | undefined>()
  const titles: Record<string, string> = { pic: 'Pictures', message: 'Words', art: 'Paint', library: 'Library', schedule: 'Automations' }
  let open = true
  $effect(() => () => { open = false })
  const locked = $derived(offline || paused || !!busy)

  let text = $state.raw('')
  // The ready words that were put there. They are no work of anybody's to lose.
  let sample = $state.raw('')
  let border = $state.raw('')
  // The live values that were put in the message, by name, and the minutes between new ones. Without minutes they come once.
  let values = $state.raw<ReadonlyMap<string, string>>(new Map())
  let every = $state.raw<number | null>(5)
  let rows = $state.raw<BoardPick['rows']>()
  let field = $state.raw<HTMLTextAreaElement>()
  let art = $state.raw(BLANK)
  let color = $state.raw('a')
  let picked = $state.raw<BoardItem | undefined>()
  // The ready drawing, and what AI should draw.
  let chosen = $state.raw('')
  let subject = $state.raw('')
  let list = $state.raw(had)
  // Which part is folded out: the time, the border or the letters.
  let fold = $state.raw('')
  let time = $state.raw('30')
  let stay = $state.raw(false)
  // Not at once: when what hangs there now has had its time.
  let later = $state.raw(false)
  // What each tab saves its draft as. `open` is another object each time the form is opened. `old` is the saved item
  // that a tab changes instead of making a new one, and the draft its cells became there, if it has any to change.
  // Words are laid out anew, so until somebody changes them the item's own cells stand.
  interface Form { name: string; by: string; rating: number; open?: object; old?: { item: BoardItem; category: BoardKind; cells: string | false } }
  const blank: Form = { name: '', by: 'Guest', rating: 3 }
  let forms = $state.raw<Record<string, Form>>({})
  const form = $derived(forms[tab] ?? blank)
  const kind = $derived<AiKind | undefined>(tab === 'pic' ? 'picture' : tab === 'message' ? 'message' : undefined)
  const wish = $derived(kind && wishes[kind])
  /** What AI makes or made, while the preview shows it. */
  const ai = $derived(wish?.on ? wish : undefined)
  const made = $derived(ai?.made)
  const idea = $derived(ai && kind && keptIdea(read, kind, ai.idea))
  const mine = $derived(ai ? undefined : form.old)
  // Its keys are closed then, and this stands where the ideas are asked for.
  const out = $derived(kind && read.ai[kind]?.out)
  // The drafts of each tab that were replaced, the last one at the end.
  interface Step { tab: string; draft: string; form: Form }
  let steps = $state.raw<Step[]>([])

  const minutes = $derived(minutesOf(time))
  const layout = $derived(layoutText(text, border, values))
  // Sent with the cells of every tab: only a message can have live values.
  const live = $derived(tab === 'message' && !ai && layout.live ? { live: { text, every } } : undefined)
  const draft = $derived(ai ? made?.frame : tab === 'message' ? mine?.cells === layout.frame && !live ? mine.item.frame : layout.frame : tab === 'art' ? art : tab === 'pic' ? chosen : picked?.frame)
  /** What is told of a send ends when the board shows something else. Until then the last reading knows whether it hangs there. A refusal
   * says nothing of the board: its reason ends when somebody else has put the same there. */
  const told = $derived(!note?.rev || note.no && note.of !== read.board.frame ? note : note.rev !== read.board.rev ? undefined : read.board.waits && !note.bad ? { ...note, text: read.board.waits, bad: stuck(read) } : note)
  const visibleNote = $derived(told?.text && told.tab === tab && (told.bad || (told.of ?? draft) === draft) ? told : undefined)
  const empty = $derived(tab === 'message' && !ai ? !text.trim() : !draft || draft === BLANK && !(tab === 'library' && picked?.live))
  const ready = $derived(!empty && !!minutes && !(tab === 'message' && !ai && layout.over))
  /** The preview shows what the controller has chosen for the board. */
  const hangs = $derived(tab !== 'art' && empty && !picked || draft === shown)
  async function refresh() {
    const next = await reading(ask)
    // A change in progress brings its own later reading.
    if (open && next && !busy) read = next
  }
  const lengths = [5, 10, 30, 60, 240]
  const lasts = (minutes: number) => !minutes ? '?' : minutes % 60 ? minutes + ' min' : minutes / 60 + ' h'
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
  // Read again for each tab, and whenever the house reports another source or that the board has taken the frame. So what is told
  // of a send, the warnings and the revision a send is checked against are for the board as it is now. What it starts with is new already.
  let begun = false
  $effect(() => {
    void [source, waits]
    if (tab && begun) void refresh()
    begun = true
  })

  async function run(what: string, body: Model, seen: (read: BoardRead) => boolean | Promise<boolean>, done: string, pauses = QUICK) {
    if (locked) return false
    const origin = tab
    busyTab = origin
    busy = what
    note = undefined
    const of = draft || undefined
    const sends = /^s(end|how)/.test(body.op as string)
    const outcome = await settle(ask, body, async next => await seen(next) && !(sends && stuck(next)), pauses, () => open)
    // Once the popup is closed only a refusal is certain.
    if (!open) return outcome.done || outcome.code === 'unconfirmed' ? undefined : false
    if (outcome.read) read = outcome.read
    busy = ''
    // It was taken if the last reading has it, whether it hangs there already or not.
    const taken = outcome.done || sends && outcome.code === 'unconfirmed' && (seen as Seen)(read)
    const no = !taken && outcome.code !== 'unconfirmed'
    note = { text: outcome.said || (taken ? done : explain(outcome.code, body.op, body.live)), bad: !taken, tab: origin, ...sends && { of, no, rev: no ? body.rev as string : read.board.rev } }
    return outcome.done
  }

  async function send() {
    const { rev } = read.board
    const of = ai && kind
    if (tab === 'library' && picked?.live) {
      void run('Sending…', { op: 'send_saved', rev, item: picked.item, minutes }, showsSent(read), 'It is on the board now.')
    } else if (draft) {
      const cells = draft
      const mark = (sent: boolean) => { if (of && wishes[of]?.made?.frame === cells) wishes = { ...wishes, [of]: { ...wishes[of]!, sent } } }
      // Marked at once, for whoever closes the popup before the answer.
      mark(true)
      // The board fills in live values itself, so what it shows can differ from the preview.
      if (await run('Sending…', { op: 'send', rev, frame: cells, minutes, stay, ...later && { wait: true }, ...live }, showsSent(read, live ? undefined : cells), 'It is on the board now.') === false) mark(false)
    }
  }
  async function save() {
    const { by, rating, open } = form
    // Only what is a change of the item goes over it, and never what AI made meanwhile.
    const old = mine
    const origin = tab
    const category = old?.category ?? (tab === 'message' ? 'message' : 'art')
    const wanted = { name: form.name.trim(), by, rating }
    // Other live values can stand in the same cells.
    const frame = old && (!old.cells || !live && !old.item.live && draft === old.item.frame) ? null : draft ?? null
    if (await run('Saving…', { ...old ? { op: 'edit', item: old.item.item } : { op: 'save', category }, frame, name: wanted.name, creator: by, rating, ...live },
      inLibrary(ask, wanted, category, frame, true, live), old ? 'Library item changed.' : 'Saved to the library.')) {
      // The item has other cells now, so its earlier drafts become drafts of their own.
      if (old) steps = steps.map(was => was.form.old === old ? { ...was, form: blank } : was)
      // Only the form that was saved is closed. Another one may have been opened there since.
      if (old ? forms[origin].old !== old : forms[origin].open !== open) return
      fill({ name: '', open: undefined, old: undefined }, origin)
      if (picked?.item === old?.item.item) picked = undefined
    }
  }
  const step = (of: string): Step => ({ tab: of, draft: JSON.stringify(of === 'art' ? art : [text, border, every]), form: forms[of] ?? blank })
  /** Remember a draft before it is replaced. */
  function keep(of: string) {
    steps = [...steps, step(of)]
  }
  /** One step back. What was there goes to the far end, so Undo comes round to it again and nothing is ever lost. */
  function restore() {
    const now = step(tab)
    // One like it would be a tap that does nothing.
    const others = steps.filter(({ tab: of, draft, form }) => of !== tab || draft !== now.draft || form.old !== now.form.old)
    const was = others.findLast(({ tab: of }) => of === tab)
    if (!was) return
    steps = [now, ...others.filter(step => step !== was)]
    // Another item has another name. For the same one, what somebody typed there stays, unless it is gone.
    if (was.form.old !== now.form.old || !now.form.name) forms = { ...forms, [tab]: was.form }
    if (tab === 'art') art = JSON.parse(was.draft)
    else {
      aside()
      ;[text, border, every] = JSON.parse(was.draft)
    }
  }
  function wipe() {
    keep(tab)
    if (tab === 'art') art = BLANK
    else {
      aside()
      text = ''
    }
  }
  /** What AI or a key brings is no change of the saved item that was open for one. Undo has that again. */
  function anew(of: string) {
    if (!forms[of]?.old) return
    keep(of)
    fill({ name: '', open: undefined, old: undefined }, of)
  }
  /** Words from a key instead of the keyboard: ready ones, or those of AI to change them. */
  function put(words: string, edge: string, own?: boolean) {
    ending(1000) // what AI wrote is asked for again where these words were
    keep('message')
    anew('message')
    aside()
    note = undefined
    text = words
    border = edge
    if (!own) sample = words
  }
  function write(before: string, after: string) {
    text = before + after
    void tick().then(() => field?.setSelectionRange(before.length, before.length))
  }
  /** A live value is deleted whole: without its last bracket its name goes too. */
  function type(next: string) {
    aside()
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
    if (item?.words) {
      set('message', false)
      ;({ text, border } = item.words)
    } else art = frame
    note = { text: item?.live?.note ?? `${change ? '' : 'Copied. '}Undo restores the earlier draft.`, bad: false, tab: next }
    jump(next)
  }
  /** Another tab than the finger asked for. An idea for AI may lie there now, and a second tap would put away what has just come. */
  function jump(to: string) {
    ending(1000)
    go?.(to)
  }

  // What AI makes. It never takes the screen away: whoever waits can pick something else, go away or stop it.
  function set(kind: AiKind, on: boolean) {
    const was = wishes[kind]
    // Why there was nothing is said once.
    if (was) wishes = { ...wishes, [kind]: on || !was.made || was.made.frame ? { ...was, on } : undefined }
  }
  const aside = () => { if (kind) set(kind, false) }
  /** The preview goes back to what was there before. The keys below it stay where they are until somebody does something. */
  const back = (made: BoardMade) => wishes = { ...wishes, [kind!]: { ...wish!, id: '', on: false, sent: true, made } }
  function stop() {
    void ask({ op: 'stop', kind, id: wish!.id }).catch(() => {})
    if (wish!.old) wishes = { ...wishes, [kind!]: { ...wish!, id: '', made: wish!.old } }
    else back({})
  }
  async function make(typed: string) {
    if (!kind || locked) return
    const idea = typed.trim().replace(/\s+/g, ' ')
    anew(tab)
    if (wish && !wish.made) {
      // It is under way already: a second request would only cost.
      if (wish.idea === idea) return set(kind, true)
      stop()
    }
    note = undefined
    const of = kind
    // The gateway takes 6 to 32 letters and digits.
    const id = Date.now().toString(36) + Math.random().toString(36).slice(2, 8)
    wishes = { ...wishes, [of]: { id, idea, on: true, old: wish?.idea === idea && wish.made?.frame ? { ...wish.made, fault: undefined } : undefined } }
    try {
      await ask({ op: 'make', kind: of, idea, id })
    } catch (error) {
      // A lost answer says nothing. The readings tell what became of it.
      if (failure(error) !== 'unconfirmed') return end(of, id, { why: explain(failure(error), 'make') })
    }
    await follow(of, id)
  }
  const follow = async (of: AiKind, id: string) => end(of, id, await answered(ask, of, id, next => { if (!busy) read = next }, () => open && wishes[of]?.id === id))
  function end(of: AiKind, id: string, made: BoardMade) {
    const now = wishes[of]
    if (!open || now?.id !== id) return
    const { old } = now
    // Without another one the first one stays, and the reason is told beside it.
    wishes = { ...wishes, [of]: { ...now, made: made.why && old ? { ...old, over: made.over, fault: made.why } : made } }
  }
  for (const of of ['picture', 'message'] as const) {
    const was = wishes[of]
    if (was && !was.made) void follow(of, was.id)
    // It has been on the board. Whoever comes back sees what hangs there now.
    else if (was?.sent) wishes = { ...wishes, [of]: undefined }
  }
  function keepIdea(on: boolean, auto: boolean) {
    // Whoever saves it may look at something else before it is saved.
    const of = kind!
    const { idea } = ai!
    void run('Saving…', { op: 'keep', kind: of, idea, on, auto }, next => keptIdea(next, of, idea)?.[1] === (on ? auto : undefined), '')
  }
  // A few colors run over the board while AI is at work, three flaps a second. The key beside the time says Stop then, and
  // something else before and after. So it counts only from the first second on: a finger may still mean what it said.
  const RUN = 'gfedcba'.padEnd(BLANK.length)
  let at = $state.raw(0)
  const works = $derived(ai && !made && ai.id)
  /** What it offers again when AI is not at work. Only what `back` leaves has no `id`: a failure while something else is shown brings no key. */
  const last = $derived(ai || !wish?.id && !wish?.made?.frame ? wish?.made : undefined)
  const says = $derived(works || !!last)
  const soon = $derived(at > 20 ? 'A little longer' : 'About 10 seconds')
  $effect(() => {
    if (!says) return
    const timer = setInterval(() => at += 1, 1000)
    return () => {
      clearInterval(timer)
      at = 0
    }
  })
  // Once it is read why there is no picture, the preview shows the board again. That it was sent is no news later.
  $effect(() => {
    // The flaps are read back every 15 seconds. Sooner, the line would say of what was sent that it is not there yet.
    const timer = made?.why ? setTimeout(() => back({ over: made.over }), 10_000) : told?.rev && !told.bad ? setTimeout(() => note = undefined, 20_000) : undefined
    return () => clearTimeout(timer)
  })
  // The lists are there at once from the last time, and each session brings them anew.
  let again = 0
  function lists() {
    clearTimeout(again)
    if (open) void ask({ op: 'ideas' }).then(answer => list = had = answer as BoardIdeas, () => { if (!list) again = window.setTimeout(lists, 3000) })
  }
  $effect(() => {
    void first
    untrack(lists)
  })
</script>

{#snippet swatches(value: string, pick: (code: string) => void, blank: string)}
  <!-- Nobody can see a black flap on this board, so in Paint it is with the letters. -->
  <div class:paints={blank} class:choices={!blank}>
    {#each blank ? SWATCHES.slice(0, -1) : SWATCHES as [code, title] (code)}
      <button type="button" class="swatch vb" aria-label={title} aria-pressed={value === code} onclick={() => pick(code)}><span data-color={code}></span></button>
    {/each}
    <button type="button" class="chip" aria-pressed={!value.trim()} onclick={() => pick(blank)}>{blank ? 'Erase' : 'None'}</button>
  </div>
{/snippet}

{#snippet folds(name: string, words: string)}
  <button type="button" class="chip" aria-expanded={fold === name} onclick={() => fold = fold === name ? '' : name}>{words}</button>
{/snippet}

{#snippet undoes()}
  <button type="button" class="chip" disabled={!steps.some(was => was.tab === tab)} onclick={restore}>Undo</button>
  <button type="button" class="chip" disabled={tab === 'art' ? empty : !text} onclick={wipe}>Clear</button>
{/snippet}

{#snippet feedback()}
  <div class="choices told" role="status" data-testid="board-note">
    {#if busy}<p>{busyTab !== tab ? (titles[busyTab] ?? 'Board') + ': ' : ''}{busy}</p>
    {:else if visibleNote}<p class:warn={visibleNote.bad} class:tint={!visibleNote.bad} class:state={!visibleNote.bad}>{visibleNote.text}</p>
    {:else if offline}<p class="warn">Offline. Changes are paused.</p>
    {:else if tab !== 'schedule'}
      <p class="state" class:tint={draft && !hangs}>{works ? (kind === 'picture' ? 'AI is drawing' : 'AI is writing') + (ai!.old ? ' another one' : '') : made?.why ? made.head ?? 'That did not work' : hangs ? waits || 'On the board now' : empty ? 'Paint with your finger' : 'Not on the board yet'}</p>
      <span class:muted={!made?.fault} class:warn={made?.fault}>{works ? ai!.old && soon : made?.fault ?? (made?.why ? '' : hangs ? source : made?.from)}</span>
    {/if}
    {#each ['picture', 'message'] as const as of (of)}
      {@const other = wishes[of]}
      {#if other && !(of === kind && other.on) && (!other.made || (other.made.why ?? other.made.frame ?? shown) !== shown)}
        <button type="button" class="chip" onclick={() => { anew(of); set(of, true); jump(of === 'picture' ? 'pic' : of) }}><Icon path={SPARK} />{!other.made ? 'AI makes a' : other.made.why ? 'No AI' : 'See the AI'} {of}</button>
      {/if}
    {/each}
    <!-- At the end: it goes by itself once the board has the frame, and no other key may come up there. -->
    {#if visibleNote?.bad}<button type="button" class="chip" disabled={locked} onclick={refresh}>Check again</button>{/if}
  </div>
{/snippet}

{#snippet composer()}
  {@const saved = tab === 'library' && picked?.live}
  <section class="card stack compose" class:draft={draft && !hangs} data-testid="board-compose">
    <div class="choices">
      {@render feedback()}
      {#if tab !== 'library' && read.can('library')}
        {#if kind && !empty && made?.frame !== undefined || tab === 'pic' && chosen && !ai}
          <button type="button" class="chip calm" onclick={() => made?.words ? put(made.words.text, made.words.border, true) : reuse({ frame: draft! }, 'art')}>{made?.words ? 'Change the words' : 'Paint on it'}</button>
        {/if}
        <button type="button" class="chip calm" disabled={!ready} aria-expanded={!!form.open} onclick={() => fill({ open: form.open ? undefined : {} })}>Save…</button>
      {/if}
    </div>
    <div class="stack hung" aria-busy={!!works} data-testid="board-preview">
      {#if tab === 'art'}
        <BoardDraw frame={art} {color} change={(next, first) => { if (first) keep('art'); art = next }} />
      {:else if works}
        <BoardFrame frame={ai!.old?.frame ?? RUN.slice(-at * 3 % RUN.length) + RUN.slice(0, -at * 3 % RUN.length)}
          note={ai!.old ? undefined : soon + '. You can do something else meanwhile.'} />
      {:else if made?.why || picked && !draft}
        <BoardFrame note={made?.why ?? 'Nothing to preview'} />
      {:else}
        <BoardFrame frame={empty ? shown : draft!} note={empty ? why : undefined} />
      {/if}
    </div>
    {#if saved}<p class="muted">{saved.note}</p>{/if}
    {#if idea && read.ai[kind!]!.when}
      <div class="choices">
        <button type="button" class="chip" role="switch" aria-checked={idea[1]} disabled={locked} onclick={() => keepIdea(true, !idea[1])}>Also by itself</button>
        <p class="muted grow">{read.ai[kind!]!.when![+idea[1]]}</p>
      </div>
    {/if}
    {#if fold === 'time'}
      <div class="choices" role="group" aria-label="Time on the board" data-testid="board-timing">
        {#each lengths as value (value)}
          <button type="button" class="chip" aria-pressed={minutes === value} onclick={() => time = value + ''}>{lasts(value)}</button>
        {/each}
        <p class="choices"><input class="time" type="text" inputmode="numeric" maxlength="4" aria-label="Minutes on the board" value={time} oninput={e => time = e.currentTarget.value} /> min</p>
        {#if !saved}
          <button type="button" class="chip" role="switch" aria-checked={stay} onclick={() => stay = !stay}>{read.stay}</button>
          {#if read.after}<button type="button" class="chip" role="switch" aria-checked={later} onclick={() => later = !later}>{read.after}</button>{/if}
        {/if}
      </div>
    {/if}
    {#if !minutes}<p class="fail" role="status">Use 1 to 1440 minutes</p>{/if}
    {#if read.board.warn}<p class="warn">{read.board.warn}</p>{/if}
    {#if form.open}
      <div class="choices">
        {#if mine}
          <p class="grow">Changes “{mine.item.name}” in the library</p>
          {#if mine.cells}<button type="button" class="chip" onclick={() => fill({ name: '', old: undefined })}>Save as new</button>{/if}
        {/if}
        <input class="grow" type="text" maxlength="100" placeholder="Name" aria-label="Name in the library" value={form.name} oninput={e => fill({ name: e.currentTarget.value })} />
        <div class="choices" role="group" aria-label="Creator">
          {#each read.creators as who (who)}<button type="button" class="chip" aria-pressed={form.by === who} onclick={() => fill({ by: who })}>{who}</button>{/each}
        </div>
        <div class="choices" role="group" aria-label="Rating">
          {#each [0, 1, 2, 3, 4, 5] as star (star)}<button type="button" class="chip" aria-pressed={form.rating === star} onclick={() => fill({ rating: star })}>{star} ★</button>{/each}
        </div>
        <BoardTap text={mine ? 'Save changes' : 'Save to library'} act={save} disabled={locked || !form.name.trim() || mine?.cells !== false && !ready} />
      </div>
    {/if}
    <div class="choices foot">
      <button type="button" class="chip" aria-expanded={fold === 'time'} aria-label="Time on the board: {lasts(minutes)}" onclick={() => fold = fold === 'time' ? '' : 'time'}><Icon name="timers" />{lasts(minutes)}{saved ? '' : (stay ? ' +' : '') + (later ? ', later' : '')}</button>
      {#if works}<BoardTap text="Stop" act={stop} disabled={!at} />
      {:else if last}<BoardTap text={last.frame ? 'Another one' : 'Try again'} disabled={locked || !at || last.over} act={() => make(wish!.idea)} />{/if}
      {#if ai && !made?.why}<button type="button" class="chip" aria-pressed={!!idea} disabled={locked || !made} onclick={() => keepIdea(!idea, false)}><Icon name="heart" />{idea ? 'Idea saved' : 'Save idea'}</button>{/if}
      <BoardTap text="Send to board" main act={send} disabled={locked || !ready} />
    </div>
  </section>
{/snippet}

{#snippet ideas(of: AiKind, late?: boolean)}
  {@const own = list?.ideas[of] ?? []}
  {@const early = Object.keys(start.ai[of]?.kept ?? {})}
  <!-- What is saved while the popup is open comes last, so no tile moves. It is in front the next time.
    A ready idea that is saved too stays where it is, with its own picture. The key is the place: two that are alike stop nothing. -->
  {#each [...(late ? Object.keys(read.ai[of]?.kept ?? {}).filter(text => !early.includes(text)) : early).filter(text => !own.some(([name]) => name.toLowerCase() === text.toLowerCase())).map(text => [text, SPARK]), ...late ? [] : own] as [text, path], place (place)}
    <button type="button" class="tile" aria-pressed={ai?.idea === text} disabled={locked || !!out} onclick={() => make(text)}><Icon {path} />{text}</button>
  {/each}
{/snippet}

<!-- Words, a drawing and a form need no typing: they can be copied, put in by a button or tapped. -->
<div class="studio" hidden={!tab} data-testid="board-studio" data-unsaved={text && text !== sample || art.trim() || Object.values(forms).some(form => form.open) ? '' : undefined}>
  {#if tab === 'schedule'}
    <BoardSchedule {read} {now} {locked} {run} />
    {@render feedback()}
  {:else}
    {@render composer()}
    <section class="card stack side">
      {#if tab === 'message'}
        {@const wanted = text.trim().replace(/\s+/g, ' ')}
        <div class="ask">
          <textarea rows="2" maxlength={MAX_TEXT} placeholder={read.ai.off || out ? 'Type your words' : 'Type your words, or an idea for AI'} aria-label="Message" data-testid="board-text" bind:this={field} value={text} oninput={e => type(e.currentTarget.value)}></textarea>
          {#if !read.ai.off}<BoardTap path={SPARK} text="AI, write this" disabled={locked || !!out || !wanted || wanted.length > 120} act={() => make(wanted)} />{/if}
        </div>
        <div class="choices">
          {@render folds('border', 'Border')}
          <button type="button" class="chip" aria-expanded={!!rows} onclick={() => rows ? rows = undefined : choose('')}>Live value</button>
          {@render undoes()}
        </div>
        {#if fold === 'border'}{@render swatches(made?.words?.border ?? border, code => made?.words ? put(made.words.text, code, true) : border = code, '')}{/if}
        {#if layout.over && !ai}<p class="fail" role="status">Lines that do not fit: {layout.over}</p>{/if}
        {#if layout.missing.length && !ai}<p class="warn" role="status">Not on the board, left blank: {layout.missing.join(' ')}</p>{/if}
        {#if live && !read.after}
          <p class="choices">New values every <input class="time" type="text" inputmode="numeric" maxlength="2" aria-label="Minutes between new values" value={every} onchange={pace} /> min <span class="muted">Empty: only when it is sent</span></p>
        {/if}
        {#if rows}
          <div class="keys rows" data-testid="board-readings">
            {#each rows as [key, name, value] (key)}<button type="button" onclick={() => choose(key)}>{name}<span>{value}</span></button>{/each}
          </div>
        {/if}
        <div class="tiles">
          {#each list?.words as [name, words, edge, path] (name)}
            <button type="button" class="tile" aria-pressed={!ai && text === words} onclick={() => put(words, edge)}><span class="vb" data-edge={edge}><Icon {path} /></span>{name}</button>
          {/each}
        </div>
        {#if read.ai.off}<p class="muted">{read.ai.off}</p>
        {:else}
          <h2>{out ?? 'AI writes a new one each time'}</h2>
          <div class="tiles">{@render ideas('message')}{@render ideas('message', true)}</div>
        {/if}
      {:else if tab === 'art'}
        {@render swatches(color, code => color = code, ' ')}
        <div class="choices">{@render undoes()}{@render folds('keys', 'Letters and black')}</div>
        {#if fold === 'keys'}
          <button type="button" class="chip" aria-pressed={color === 'h'} onclick={() => color = 'h'}>Black</button>
          <div class="keys" role="group" aria-label="Characters">
            {#each CHARACTERS as key (key)}
              <button type="button" class="chip" aria-pressed={color === key} onclick={() => color = key}>{key}</button>
            {/each}
          </div>
        {/if}
      {:else if tab === 'pic'}
        {#if read.ai.off}<p class="muted">{read.ai.off}</p>
        {:else}
          <div class="ask">
            <input type="text" maxlength="120" placeholder="What should AI draw?" aria-label="Picture subject" disabled={!!out} value={out ?? subject} oninput={e => subject = e.currentTarget.value} />
            <BoardTap path={SPARK} text="Draw it" disabled={locked || !!out || !subject.trim()} act={() => make(subject)} />
          </div>
        {/if}
        <div class="tiles pics">
          {#if !read.ai.off}{@render ideas('picture')}{/if}
          {#each list?.pictures as [name, frame, image] (name)}
            <button type="button" class="tile" aria-pressed={!ai && chosen === frame} onclick={() => { aside(); note = undefined; chosen = frame }}><img src={image} alt="" />{name}</button>
          {/each}
          {#if !read.ai.off}{@render ideas('picture', true)}{/if}
        </div>
      {:else if tab === 'library'}
        <BoardLibrary {ask} {read} {locked} {picked} {run} {pick} reuse={(item, category, change) => reuse(item, category, item, change)} />
      {/if}
    </section>
  {/if}
</div>

<style>
  /* Text, chips, the frame of the board and notices are styled once for the whole popup, in BoardDetail. */
  .studio > :global(.card) { overflow-y: auto; touch-action: pan-y; }
  .studio > :global(.card > *) { flex: none; }
  .studio :global(:is(input, select)), textarea { width: 100%; min-height: 48px; padding: 8px 12px; border: 1px solid var(--line); border-radius: var(--control); background: var(--canvas); color: var(--ink); font: 400 17px/24px var(--font); }
  .compose > .hung { flex: 1 1 0; min-height: 120px; }
  /* What is not on the board yet has a mark of its own around it. */
  .draft > .hung > :global(*) { outline: 3px dashed var(--primary); outline-offset: 12px; }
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
  .paints { display: grid; grid-template-columns: repeat(4, 1fr); gap: 8px; }
  .paints > * { width: auto; height: var(--big, 120px); border-radius: var(--control); }
  textarea { resize: none; }
  .told { flex: 1; }
  /* The key that leads to AI is as wide as its longest words: when it says something else it must not come up a line. */
  .told > .chip:has(> :global(svg)) { min-width: 13.7em; }
  .studio .state { font: 600 var(--say, 20px)/1.2 var(--font); }
  .ask { display: flex; gap: 8px; }
  .ask > :global(.chip) { flex: none; height: auto; background: var(--selected); color: var(--on-selected); }
  .foot > :global(.chip) { min-height: var(--send, 60px); }
  .foot > :global(.chip), .paints > .chip, .ask > :global(:is(input, textarea, .chip)) { font-size: var(--word, 16px); line-height: 1.35; }
  /* The keys that change what they say are always as wide as their longest words. */
  .foot > :global(:nth-child(2)) { min-width: 7.4em; }
  .foot > [aria-pressed] { min-width: 9.1em; }
  .foot > :global(.primary) { flex: 1; font-size: calc(var(--word, 16px) * 1.4); }
  .tiles { display: grid; grid-template-columns: repeat(3, 1fr); gap: 8px; }
  .tile { display: flex; align-items: center; gap: 9px; min-height: var(--tile, 60px); padding: 6px 8px; border-radius: var(--control); background: var(--high); font: 500 var(--name, 16px)/1.2 var(--font); }
  .tile :global(svg) { width: var(--sign, 28px); height: var(--sign, 28px); }
  .tile > span { display: contents; }
  .pics > * { flex-direction: column; justify-content: center; gap: 5px; text-align: center; }
  img { width: 100%; border-radius: 5px; }
  @media (min-height: 900px) {
    .studio { --big: 190px; --say: 34px; --send: 84px; --tile: 104px; --name: 23px; --sign: 46px; --word: 22px; }
    .tiles, .paints { gap: 12px; }
  }
  /* The form of a saved item just fits a low screen. What makes it taller scrolls, and the keys stay where they are. */
  @media (min-width: 861px) and (max-height: 800px) {
    .compose { scroll-padding-bottom: 90px; }
    .compose > .hung { min-height: 100px; }
    .foot { position: sticky; bottom: -14px; margin: -8px 0 -14px; padding: 8px 0 14px; background: var(--surface); }
  }
  @media (max-width: 860px) { .studio > :global(.card), .compose > .hung { flex: none; overflow: visible; } .compose > .hung { container-type: normal; } .hung > :global(*) { width: calc(100% - 20px); } }
</style>
