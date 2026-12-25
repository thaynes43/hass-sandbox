<script module lang="ts">
  // The order and the filters last as long as the page, as on the original card.
  let kept: Record<string, string> = { sort: 'new', creator: '', stars: '0' }
</script>

<script lang="ts">
  import { inLibrary, unread, type Ask, type BoardItem, type BoardKind, type BoardPage, type BoardRead } from '../core/board-actions.ts'
  import { ending } from '../core/opening.ts'
  import type { Model } from '../core/protocol.ts'
  import BoardFrame from './BoardFrame.svelte'
  import BoardTap from './BoardTap.svelte'

  let { ask, read, locked, picked, run, pick, reuse }: {
    ask: Ask; read: BoardRead; locked: boolean; picked: BoardItem | undefined
    run: (what: string, body: Model, seen: (read: BoardRead) => boolean | Promise<boolean>, done: string) => Promise<boolean | undefined>
    pick: (item: BoardItem | undefined) => void
    reuse: (item: BoardItem, category: BoardKind, change?: boolean) => void
  } = $props()
  const names = { message: 'Messages', art: 'Artwork' }
  let category = $state.raw<BoardKind>('message')
  let page = $state.raw(0)
  let wanted = $state.raw(kept)
  let list = $state.raw<BoardPage | undefined>()
  let problem = $state.raw('')
  let turn = 0

  async function load() {
    const mine = ++turn
    problem = ''
    try {
      const next = await ask({ op: 'library', category, page, ...wanted }) as BoardPage
      // A slower answer for another page or list never replaces this one.
      if (mine !== turn) return
      list = next
      // An item changed or deleted elsewhere is no longer the one that was chosen.
      if (picked && !next.items.some(row => row.item === picked.item)) pick(undefined)
    } catch (error) {
      if (mine === turn) problem = unread(error)
    }
  }
  // Each new reading of the board follows a change or a refusal, so the list is read again with it.
  $effect(() => {
    void read
    void load()
    return () => { turn += 1 }
  })
  function show(next: BoardKind) {
    // The list that is shown already only goes back to its first page. Nothing would read it again.
    if (next !== category) list = undefined
    category = next
    turnTo(0)
  }
  function turnTo(next: number) {
    page = next
    pick(undefined)
  }
  function narrow(key: string, value: string) {
    wanted = kept = { ...wanted, [key]: value }
    turnTo(0)
  }
  async function change(what: string, op: string, item: BoardItem, seen: () => Promise<boolean>, done: string) {
    if (await run(what, { op, item: item.item }, seen, done)) {
      ending(1000) // another item lies where the keys were
      pick(undefined)
    }
  }
  function choose(item: BoardItem) {
    if (!picked) ending(1000) // the keys come up over the lower items
    pick(item)
  }
</script>

<div class="choices" role="group" aria-label="Library">
  {#each ['message', 'art'] as const as kind (kind)}
    <button type="button" class="chip" aria-pressed={category === kind} onclick={() => show(kind)}>{names[kind]} {read.library?.[kind] ?? ''}</button>
  {/each}
</div>
{#if problem}
  <div class="choices">
    <p class="warn grow" role="status">{problem}</p>
    <button type="button" class="chip" onclick={load}>Try again</button>
  </div>
{:else if !list}<p class="muted wait">Loading…</p>
{:else}
  <div class="filters">
    {#each list.filters as { key, label, value, options } (key)}
      <select aria-label={label} {value} onchange={event => narrow(key, event.currentTarget.value)}>
        {#each options as [id, text] (id)}<option value={id}>{text}</option>{/each}
      </select>
    {/each}
  </div>
  <!-- Above the items: a last page with only a few of them moves neither key. -->
  {#if list.pages > 1}
    {@const at = list.page}
    <div class="choices">
      <button type="button" class="chip" disabled={!at} onclick={() => turnTo(at - 1)}>Previous</button>
      <span class="grow muted">Page {at + 1} of {list.pages}</span>
      <button type="button" class="chip" disabled={at + 1 >= list.pages} onclick={() => turnTo(at + 1)}>Next</button>
    </div>
  {/if}
  <div class="items" data-testid="board-library">
    {#each list.items as item (item.item)}
      <button type="button" class="item" aria-pressed={picked?.item === item.item} onclick={() => choose(item)}>
        {#if item.frame}<BoardFrame frame={item.frame} />{/if}
        <span class="ell">{item.name}</span>
        <span class="muted">{item.note}</span>
      </button>
    {/each}
  </div>
  {#if !list.items.length}<p class="muted">Nothing saved here{read.library?.[category] ? ' with this creator and rating' : ' yet'}</p>{/if}
  {#if picked}
    {@const item = picked}
    {@const other = category === 'art' ? 'message' : 'art'}
    <!-- Stays in reach at the bottom of the list, so choosing an item never moves the tiles. -->
    <div class="chosen choices">
      <button type="button" class="chip" onclick={() => reuse(item, category, true)}>Edit</button>
      {#if item.frame}<button type="button" class="chip" onclick={() => reuse(item, category)}>Edit a copy</button>{/if}
      <BoardTap text="Move to {names[other]}" disabled={locked} act={() => void change('Moving…', 'move', item, inLibrary(ask, item, other), `Moved to ${names[other]}.`)} />
      <BoardTap text="Delete" confirm="Delete for good?" label="Delete {item.name}" disabled={locked}
        act={() => void change('Deleting…', 'delete', item, inLibrary(ask, item, category, null, false), 'Deleted from the library.')} />
    </div>
  {/if}
{/if}

<style>
  .items { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px; }
  .item { display: flex; flex-direction: column; gap: 4px; min-width: 0; padding: 8px; border-radius: var(--control); background: var(--high); font: 500 16px/20px var(--font); }
  .filters { display: flex; gap: 8px; }
  .chosen { position: sticky; bottom: -14px; padding: 10px 0 14px; background: var(--surface); }
</style>
