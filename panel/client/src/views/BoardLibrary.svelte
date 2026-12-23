<script lang="ts">
  import { failure, explain, readPage, type Ask, type BoardItem, type BoardPage, type BoardRead } from '../core/board-actions.ts'
  import type { Model } from '../core/protocol.ts'
  import BoardFrame from './BoardFrame.svelte'
  import BoardTap from './BoardTap.svelte'

  let { ask, read, locked, picked, run, pick }: {
    ask: Ask; read: BoardRead; locked: boolean; picked: BoardItem | undefined
    run: (what: string, body: Model, seen: (read: BoardRead) => boolean | Promise<boolean>, done: string) => Promise<boolean>
    pick: (item: BoardItem | undefined) => void
  } = $props()
  let category = $state.raw<'message' | 'art'>('message')
  let page = $state.raw(0)
  let list = $state.raw<BoardPage | undefined>()
  let problem = $state.raw('')
  let name = $state('')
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
{#if problem}<p class="warn" role="status">{problem}</p>
{:else if !list}<p class="muted">Loading…</p>
{:else}
  <div class="items" data-testid="board-library">
    {#each list.items as item (item.item)}
      <button type="button" class="item" aria-pressed={picked?.item === item.item} onclick={() => choose(item)}>
        {#if item.frame}<BoardFrame frame={item.frame} />{/if}
        <span class="ell">{item.name}</span>
        <span class="muted">{item.rating ? item.rating + (item.rating === 1 ? ' star' : ' stars') : 'Not rated'}{item.live ? ' · live values' : ''}</span>
      </button>
    {:else}<p class="muted">Nothing saved here</p>{/each}
  </div>
  {#if list.pages > 1}
    <div class="choices">
      <button type="button" class="chip" disabled={!list.page} onclick={() => turnTo(page - 1)}>Newer</button>
      <span class="grow muted">Page {list.page + 1} of {list.pages}</span>
      <button type="button" class="chip" disabled={list.page + 1 >= list.pages} onclick={() => turnTo(page + 1)}>Older</button>
    </div>
  {/if}
  {#if picked}
    {@const item = picked}
    <input type="text" maxlength="40" aria-label="Item name" bind:value={name} />
    <div class="choices" role="group" aria-label="Rating">
      {#each [0, 1, 2, 3, 4, 5] as stars (stars)}
        <button type="button" class="chip" aria-pressed={rating === stars} aria-label="{stars} stars" onclick={() => rating = stars}>{stars}</button>
      {/each}
    </div>
    <div class="choices">
      <BoardTap disabled={locked || !name.trim() || name.trim() === item.name && rating === item.rating} act={() => edit(item)}>Save name and rating</BoardTap>
      <BoardTap confirm="Delete for good?" label="Delete {item.name}" disabled={locked} act={() => remove(item)}>Delete</BoardTap>
    </div>
  {/if}
{/if}

<style>
  .choices { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; }
  .chip { min-height: 56px; padding: 0 18px; background: var(--high); }
  .chip[aria-pressed='true'], .item[aria-pressed='true'] { background: var(--selected); color: var(--on-selected); }
  .chip:disabled { opacity: 0.55; }
  .items { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; }
  .item { display: flex; flex-direction: column; gap: 4px; min-width: 0; padding: 10px; border-radius: var(--control); background: var(--high); font: var(--label); }
  .item > :global(.vb) { width: 100%; }
  .muted { font: var(--detail); }
  .warn { padding: 8px 14px; border-radius: var(--control); }
  input { width: 100%; min-height: 56px; padding: 12px 14px; border: 1px solid var(--line); border-radius: var(--control); background: var(--canvas); color: var(--ink); font: var(--body); }
</style>
