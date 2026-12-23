<script lang="ts">
  import { onMount } from 'svelte'
  import { movieTileRequest, timerTileEpoch } from '../core/card-actions.ts'
  import { failure, movieRequests, titleOf } from '../core/movie-actions.ts'
  import type { MovieRow } from '../core/movie-view.ts'

  // The question sits on the poster it is about and names it. The title is fixed when it opens:
  // whatever the row does next, only that title can be sent, by the key the gateway gives it.
  let { movie, close }: { movie: MovieRow; close: () => void } = $props()
  // svelte-ignore state_referenced_locally
  const title = movie
  const epoch = timerTileEpoch()
  const requests = epoch === undefined ? undefined
    : movieRequests(movieTileRequest, epoch, () => new Promise(resolve => setTimeout(resolve, 1500)))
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
      // It stays on the poster until the next list arrives without the title.
      note = 'Dismissed'
    } catch (error) {
      note = failure(error, 'dismiss')
    }
    sending = false
  }
</script>

<div class="ask" role="alertdialog" aria-label="Dismiss {title.title}" data-testid="movie-tile-ask">
  <p role="status">{note || (sending ? 'Dismissing…' : `Dismiss ${title.title}?`)}</p>
  <!-- Keep comes first and takes the focus, so a second tap on the cross cannot confirm. -->
  <button type="button" bind:this={keep} data-testid="movie-tile-keep" disabled={sending} onclick={close}>{note ? 'Close' : 'Keep'}</button>
  {#if !note}<button type="button" class="yes" data-testid="movie-tile-yes" disabled={sending} onclick={dismiss}>Dismiss</button>{/if}
</div>

<style>
  .ask {
    position: absolute;
    inset: 0;
    display: grid;
    grid-template-rows: minmax(0, 1fr);
    grid-auto-rows: minmax(30px, 48px);
    gap: 4px;
    padding: 4px;
    border: 1px solid var(--line);
    border-radius: var(--inner);
    background: #0a0a0ef5;
    color: #fff;
    font-size: max(12px, .75em);
  }
  p { align-self: center; max-height: 100%; overflow: auto; text-align: center; line-height: 1.2; overflow-wrap: anywhere; }
  button { border-radius: 8px; background: #ffffff24; text-align: center; font-weight: 600; }
  .yes { background: #b3363e; color: #fff; }
</style>
