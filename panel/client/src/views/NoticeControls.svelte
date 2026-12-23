<script lang="ts">
  import { tileEpoch, tileRequest } from '../core/card-actions.ts'
  import { noticeTile } from '../core/notice-tile.ts'
  import type { Notice, NoticeSlide } from '../core/notice-view.ts'
  import Icon from '../shell/Icon.svelte'
  import { devicePress } from './device-press.ts'

  // The shared half of Home's Notifications, loaded on a control display only: every display turns,
  // pauses and dismisses together, as with the deployed card. The gateway checks each request.
  let { slide, held, choose }: {
    slide: NoticeSlide
    /** True while this display keeps the reader's choice. */
    held: boolean
    /** Keeps this display on the slide it shows. */
    choose: () => void
  } = $props()

  // A tap this soon after the card turned by itself may have been meant for the notice before it.
  const SETTLE_MS = 700
  const tile = noticeTile(async (body) => tileRequest('notice', tileEpoch() ?? -1, body))
  const { press, move, cancel, keyPress, invoke } = devicePress()
  let note: { key: string; text: string } | undefined = $state.raw()
  let last = ''
  let turned = 0
  $effect(() => {
    if (slide.key !== last && last) turned = Date.now()
    last = slide.key
  })

  export const show = (notice: Notice) => void tile.show(notice)
  export const play = () => void tile.play()

  // Bound when the finger lands, so a notice that turns before it lifts is not the one dismissed.
  const dismissing = ({ key, notice }: NoticeSlide) => {
    const early = !held && Date.now() - turned < SETTLE_MS
    return async () => {
      if (early) {
        if (slide.key === key) choose()
        note = { key: slide.key, text: 'This one just came up. Tap again to dismiss it.' }
        return
      }
      note = { key, text: 'Dismissing…' }
      const text = await tile.clear(notice!)
      note = text ? { key, text } : undefined
    }
  }
</script>

{#if slide.notice}
  <div class="controls">
    <button type="button" aria-label="Dismiss on every display" data-testid="notice-clear"
      onpointerdown={(event) => press(event, dismissing(slide))} onpointermove={move} onpointercancel={cancel} onblur={cancel}
      onkeydown={(event) => keyPress(event, dismissing(slide))} onclick={(event) => invoke(event, dismissing(slide))}><Icon name="trash" /></button>
    {#if note?.key === slide.key}<span class="tag" role="status" data-testid="notice-note">{note.text}</span>{/if}
  </div>
{/if}

<style>
  .controls {
    position: absolute;
    top: 6px;
    left: 6px;
    display: flex;
    align-items: center;
    gap: 6px;
    max-width: calc(100% - 12px);
  }
  button, .tag { background: var(--surface); color: var(--ink); }
  button {
    display: grid;
    flex: none;
    place-items: center;
    width: 48px;
    min-width: 0;
    height: 48px;
    min-height: 0;
    border-radius: 50%;
    opacity: .9;
  }
  button:active { background: var(--high); opacity: 1; }
  .tag { white-space: normal; }
</style>
