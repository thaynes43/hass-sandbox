<script lang="ts">
  import type { Snippet } from 'svelte'
  import { failure, explain, readPage, type Ask, type BoardItem, type BoardPage, type BoardRead } from '../core/board-actions.ts'
  import type { Model } from '../core/protocol.ts'
  import BoardFrame from './BoardFrame.svelte'
  import BoardTap from './BoardTap.svelte'

  let { ask, read, locked, picked, run, pick, reuse, stars }: {
    ask: Ask; read: BoardRead; locked: boolean; picked: BoardItem | undefined
    run: (what: string, body: Model, seen: (read: BoardRead) => boolean | Promise<boolean>, done: string) => Promise<boolean>
    pick: (item: BoardItem | undefined) => void
    reuse: (item: BoardItem, category: 'message' | 'art') => void
    stars: Snippet<[number, (value: number) => void]>
  } = $props()
  let category = $state.raw<'message' | 'art'>('message')
  let page = $state.raw(0)
  let list = $state.raw<BoardPage | undefined>()
  let problem = $state.raw('')
  let name = $state.raw('')
  let rating = $state.raw(0)
  let turn = 0

  async function fetchPage() {
    const next = readPage(await ask({ op: 'library', category, page }))
    if (!next) throw new Error('unavailable')
    return next
  }
  async function load() {
    const mine = ++turn
    problem = ''
    try {
      const next = await fetchPage()
      // A slower answer for another page or list never replaces this one.
      if (mine !== turn) return
      list = next
      // An item changed or deleted elsewhere is no longer the one that was chosen.
      if (picked && !next.items.some(row => row.item === picked.item)) choose(undefined)
    } catch (error) {
      if (mine === turn) problem = explain(failure(error) === 'unconfirmed' ? 'unavailable' : failure(error))
    }
  }
  // Each new reading of the board follows a change or a refusal, so the list is read again with it.
  $effect(() => {
    void read
    void load()
    return () => { turn += 1 }
  })
  function show(next: 'message' | 'art') {
    category = next
    page = 0
    list = undefined
    choose(undefined)
  }
  function turnTo(next: number) {
    page = next
    choose(undefined)
  }
  function choose(item: BoardItem | undefined) {
    pick(item)
    name = item?.name ?? ''
    rating = item?.rating ?? 0
  }
  async function change(what: string, body: Model, seen: (read: BoardRead) => boolean | Promise<boolean>, done: string) {
    if (await run(what, body, seen, done)) choose(undefined)
  }
  function edit(item: BoardItem) {
    const wanted = name.trim()
    // The renamed item stays on its page: the list is ordered by when it was made.
    void change('Saving…', { op: 'edit', item: item.item, name: wanted, rating },
      () => fetchPage().then(next => next.items.some(row => row.name === wanted && row.rating === rating), () => false), 'Library item changed.')
  }
  function remove(item: BoardItem) {
    const count = read.library?.[category] ?? 0
    void change('Deleting…', { op: 'delete', item: item.item }, ({ library }) => !!library && library[category] < count, 'Deleted from the library.')
  }
</script>

<div class="choices" role="group" aria-label="Library">
  <button type="button" class="chip" aria-pressed={category === 'message'} onclick={() => show('message')}>Messages {read.library?.message ?? ''}</button>
  <button type="button" class="chip" aria-pressed={category === 'art'} onclick={() => show('art')}>Artwork {read.library?.art ?? ''}</button>
</div>
{#if problem}
  <div class="choices">
    <p class="warn grow" role="status">{problem}</p>
    <button type="button" class="chip" onclick={load}>Try again</button>
  </div>
{:else if !list}<p class="muted">Loading…</p>
{:else}
  <div class="items" data-testid="board-library">
    {#each list.items as item (item.item)}
      <button type="button" class="item" aria-pressed={picked?.item === item.item} onclick={() => choose(item)}>
        {#if item.frame}<BoardFrame frame={item.frame} />{/if}
        <span class="ell">{item.name}</span>
        <span class="muted">{item.rating ? item.rating + ' ★' : 'Not rated'}{item.live ? ' · live values' : ''}</span>
      </button>
    {/each}
  </div>
  {#if !list.items.length}<p class="muted">No saved {category === 'art' ? 'artwork' : 'messages'} yet</p>{/if}
  {#if list.pages > 1}
    {@const at = list.page}
    <div class="choices">
      <button type="button" class="chip" disabled={!at} onclick={() => turnTo(at - 1)}>Newer</button>
      <span class="grow muted">Page {at + 1} of {list.pages}</span>
      <button type="button" class="chip" disabled={at + 1 >= list.pages} onclick={() => turnTo(at + 1)}>Older</button>
    </div>
  {/if}
  {#if picked}
    {@const item = picked}
    <!-- Stays in reach at the bottom of the list, so choosing an item never moves the tiles. -->
    <div class="chosen">
      <input type="text" maxlength="40" aria-label="Item name" bind:value={name} />
      {@render stars(rating, value => rating = value)}
      <div class="choices">
        <BoardTap text="Save changes" disabled={locked || !name.trim() || name.trim() === item.name && rating === item.rating} act={() => edit(item)} />
        {#if item.frame}<button type="button" class="chip" onclick={() => reuse(item, category)}>Edit a copy</button>{/if}
        <BoardTap text="Delete" confirm="Delete for good?" label="Delete {item.name}" disabled={locked} act={() => remove(item)} />
      </div>
    </div>
  {/if}
{/if}

<style>
  .items { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px; }
  .item { display: flex; flex-direction: column; gap: 4px; min-width: 0; padding: 8px; border-radius: var(--control); background: var(--high); font: 500 16px/20px var(--font); }
  .chosen { position: sticky; bottom: -14px; display: grid; gap: 8px; padding: 10px 0 14px; background: var(--surface); }
</style>
