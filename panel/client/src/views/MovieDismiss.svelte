<script lang="ts">
  import { onMount } from 'svelte'
  import { give, tileEpoch, tileRequest } from '../core/card-actions.ts'
  import { failure, movieRequests, titleOf } from '../core/movie-actions.ts'
  import type { MovieRow } from '../core/movie-view.ts'
  import Poster from './Poster.svelte'

  // The question shows the poster it is about and names it. The title is fixed when it opens:
  // whatever the row does next, only that title can be sent, by the key the gateway gives it.
  let { movie, close }: { movie: MovieRow; close: () => void } = $props()
  // svelte-ignore state_referenced_locally
  const title = movie
  const epoch = tileEpoch()
  const requests = epoch === undefined ? undefined
    : movieRequests((_, epoch, body) => tileRequest('movie', epoch, body, given), epoch, () => new Promise(resolve => setTimeout(resolve, 1500)))
  /** Reading the list and dismissing one of it are one command. */
  let given: number | undefined
  let keep: globalThis.HTMLButtonElement
  let sending = $state.raw(false)
  let note = $state.raw('')

  onMount(() => {
    keep.focus({ preventScroll: true })
    return () => requests?.close()
  })

  async function dismiss() {
    sending = true
    try {
      const key = titleOf(await requests?.read() ?? null, title)?.key
      if (!requests || !key) throw new Error(requests ? 'conflict' : 'unavailable')
      await requests.write({ op: 'dismiss', key })
      // It stays until the next list arrives without the title.
      note = 'Dismissed'
    } catch (error) {
      note = failure(error, 'dismiss')
    }
    sending = false
  }
</script>

<div class="ask" role="alertdialog" aria-label="Dismiss {title.title}">
  <Poster revision={title.art} />
  <p role="status">{note || (sending ? 'Dismissing…' : `Dismiss ${title.title}?`)}</p>
  <!-- Keep comes first and takes the focus, so a second tap on the cross cannot confirm. -->
  <button type="button" bind:this={keep} data-testid="movie-tile-keep" disabled={sending} onclick={close}>{note ? 'Close' : 'Keep'}</button>
  {#if !note}<button type="button" class="yes" data-testid="movie-tile-yes" disabled={sending} onclick={() => give(number => { given = number; return dismiss() })}>Dismiss</button>{/if}
</div>

<style>
  /* In place of the row, so both answers have a full touch target at every size. */
  .ask {
    z-index: 1;
    display: grid;
    grid-template: minmax(0, 1fr) clamp(40px, 4.8vh, 52px) / auto repeat(2, minmax(0, 1fr));
    gap: 6px 10px;
    padding: 6px;
    border-radius: var(--inner);
    background: var(--high);
    color: var(--ink);
  }
  .ask > :global(.print) { grid-row: 1 / 3; height: 100%; border-radius: calc(var(--inner) - 4px); }
  p { grid-column: 2 / 4; align-self: center; max-height: 100%; overflow: auto; font: 600 clamp(14px, 1.9vh, 20px)/1.25 var(--font); }
  button { min-height: 0; border-radius: var(--control); background: color-mix(in srgb, currentColor 14%, transparent); text-align: center; font-weight: 600; }
  .yes { background: var(--error); color: var(--on-error); }
</style>
