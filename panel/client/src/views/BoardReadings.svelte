<script module lang="ts">
  // The card or room last looked at, for the next value.
  let last = ''
</script>

<script lang="ts">
  import { explain, failure, type Ask, type BoardReadings } from '../core/board-actions.ts'

  // What a message can show live: first the card or room, then its readings with their values now.
  let { ask, pick }: { ask: Ask; pick: (name: string, value: string) => void } = $props()
  let group = $state.raw(last)
  let groups = $state.raw<string[] | undefined>()
  let rows = $state.raw<BoardReadings['rows'] | undefined>()
  let problem = $state.raw('')
  let turn = 0

  async function show(next: string) {
    const mine = ++turn
    group = last = next
    problem = ''
    rows = undefined
    try {
      const answer = await ask({ op: 'readings', group: next }) as BoardReadings
      if (mine === turn) ({ groups, rows } = answer)
    } catch (error) {
      if (mine === turn) problem = explain(failure(error) === 'unconfirmed' ? 'unavailable' : failure(error))
    }
  }
  $effect(() => {
    void show(last)
    return () => { turn += 1 }
  })
</script>

<div class="stack readings" data-testid="board-readings">
  {#if group}
    <button type="button" class="chip" aria-label="All cards and rooms" onclick={() => show('')}>‹ {group}</button>
  {/if}
  {#if problem}
    <div class="choices">
      <p class="warn grow" role="status">{problem}</p>
      <button type="button" class="chip" onclick={() => show(group)}>Try again</button>
    </div>
  {:else if group}
    {#each rows as [name, value] (name)}
      <button type="button" class="line" onclick={() => pick(name, value)}><span>{name}</span><b>{value}</b></button>
    {:else}<p class="muted">{rows ? 'Nothing to read here now' : 'Loading…'}</p>{/each}
  {:else}
    <div class="choices">
      {#each groups as name (name)}<button type="button" class="chip" onclick={() => show(name)}>{name}</button>
      {:else}<p class="muted">{groups ? 'No readings' : 'Loading…'}</p>{/each}
    </div>
  {/if}
</div>

<style>
  .readings { gap: 8px; }
  .readings > .chip { align-self: flex-start; }
  .line { min-height: 48px; padding: 6px 14px; border-radius: var(--control); background: var(--high); font: 400 16px/20px var(--font); }
  .line > b { text-align: right; font-weight: 600; }
</style>
