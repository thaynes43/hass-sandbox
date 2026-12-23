<script lang="ts">
  import { onMount, untrack, type Snippet } from 'svelte'
  import { cardEpoch, cardRequest } from '../core/card-actions.ts'
  import { labels, musicSheet, playerEntry, type Operation, type Player } from '../core/music-sheet.ts'
  import { volumeDrag } from '../core/music-volume.ts'
  import type { Entry } from '../core/view-model.ts'
  import { controls as deviceControls } from '../shell/controls.ts'
  import DeviceActions from './DeviceActions.svelte'
  import { detail, route, session, themeOpen } from '../shell/runtime.ts'
  import { devicePress } from './device-press.ts'

  let { entry, board }: { entry: Entry; board: Snippet<[Entry, Snippet?]> } = $props()

  const home = route.get().kind === 'home'
  const key = untrack(() => entry.key)
  const layer = detail.get()
  const sheet = musicSheet(key, cardEpoch(), epoch =>
    layer !== null && detail.get() === layer && entry?.key === key && !themeOpen.get() && cardEpoch() === epoch, cardRequest)

  onMount(() => {
    // Observe every invalidation, even a disconnect followed by the same numeric epoch.
    if (!home || !sheet.live()) return
    const check = () => { sheet.live() }
    const stops = [session.state.subscribe(check), detail.subscribe(check), themeOpen.subscribe(check)]
    void sheet.read()
    // Mapped speakers outside the active room are only projected on a card read.
    const timer = window.setInterval(() => {
      if (sheet.live()) void sheet.read()
      else window.clearInterval(timer)
    }, 3000)
    return () => {
      sheet.close()
      window.clearInterval(timer)
      for (const stop of stops) stop()
    }
  })

  const player = $derived($sheet.current)
  // Preserve the existing context-correlated command handles for the opening
  // speaker. A different speaker can never borrow a handle from this entry.
  const original = $derived(player && (player.id === entry.key || player.home === entry.key))
  const local = $derived(original && $deviceControls?.has(entry) ? $deviceControls.adjustments(entry) : [])
  const pending = $derived($sheet.pending || local.some(button => button.pending))
  const note = $derived(local.find(button => button.note)?.note || $sheet.note)
  let choosing = $state(false)
  let draft = $state.raw<number | null>(null)
  const drag = volumeDrag(value => draft = value)
  const volume = $derived.by(() => {
    const source = player
    if (!source || source.percent === null || !source.actions.includes('volume') || choosing || $sheet.confirming) return
    return {
      value: source.percent, enabled: !pending, pending,
      invoke: (percent: number) => void sheet.act(source, 'volume', percent),
    }
  })
  const shown = $derived(draft ?? volume?.value ?? 0)
  $effect(() => drag.sync(player, volume))
  let previous = untrack(() => entry)
  $effect(() => {
    if (entry === previous) return
    previous = entry
    if (original) {
      drag.cancel()
      void sheet.read()
    } else {
      sheet.live()
    }
  })

  const { press, move, cancel, keyPress, invoke } = devicePress()
  function action(source: Player, op: Operation, percent?: number) {
    return () => { if (!pending) void sheet.act(source, op, percent) }
  }
  function granted(source: Player, send: () => void) {
    return () => { if (player === source && !pending && sheet.live()) send() }
  }
  function choose(id: string) {
    return () => {
      sheet.select(id)
      choosing = false
    }
  }
</script>

{#snippet button(label: string, id: string, run: () => void, disabled = false)}
  <button type="button" class="chip" data-testid={id} disabled={pending || disabled}
    onpointerdown={event => press(event, run)} onpointermove={move} onpointercancel={cancel} onblur={cancel}
    onkeydown={event => keyPress(event, run)} onclick={event => invoke(event, run)}>{label}</button>
{/snippet}

{#snippet controls()}
  {#if player}
    {#key player.id}
      <section class="controls" aria-label="Music controls" aria-busy={pending}>
        {#if choosing}
          <div class="choices">
            {#each $sheet.players as option (option.id)}
              {@render button(option.label, 'music-player', choose(option.id))}
            {/each}
          </div>
          <p class="muted">Choose a player to control</p>
        {:else if $sheet.confirming}
          <div class="actions">
            {@render button('Turn off ' + player.label + '?', 'music-confirm', action(player, 'off'))}
            {@render button('Cancel', 'music-cancel', choose(player.id))}
          </div>
        {:else}
          {#if volume}
            <div class="actions">
              {#if !local.length}
                {@render button('−5%', 'volume-down', action(player, 'volume', Math.max(0, volume.value - 5)), volume.value === 0)}
              {/if}
              <div class="slider" role="slider" tabindex="0" data-testid="volume-slider"
                aria-label="Volume {player.label}" aria-valuemin="0" aria-valuemax="100" aria-valuenow={shown} aria-valuetext="{shown}%"
                aria-disabled={!volume.enabled} aria-busy={volume.pending}
                onpointerdown={event => player && drag.down(event, player, volume)} onpointermove={drag.move} onpointerup={drag.up}
                onpointercancel={drag.cancel} onlostpointercapture={drag.cancel} onblur={drag.cancel}
                onkeydown={event => player && drag.keydown(event, player, volume)} onkeyup={drag.keyup}>
                <span class="track"><span class="volume-fill" data-width={shown}></span></span>
              </div>
              {#if !local.length}
                {@render button('+5%', 'volume-up', action(player, 'volume', Math.min(100, volume.value + 5)), volume.value === 100)}
              {/if}
            </div>
          {/if}
          <div class="actions">
            {#if $sheet.players.length > 1}
              {@render button('Players', 'music-choose', () => choosing = true)}
            {/if}
            {#each local as adjustment (adjustment.id)}
              {@render button(adjustment.label, adjustment.id, granted(player, adjustment.invoke), !adjustment.enabled)}
            {/each}
            {#each player.actions as op (op)}
              {#if op !== 'volume' && !(local.length && (op === 'play' || op === 'pause'))}
                {@render button(labels[op], 'media-' + op, action(player, op))}
              {/if}
            {/each}
          </div>
          <p class="muted" role="status" data-testid="volume-preview">
            {draft !== null ? 'Release to set ' + draft + '%' : pending ? ($sheet.pending ? $sheet.note : 'Updating…') :
              note || (player.muted ? 'Muted' : !player.actions.length && !local.length ? 'View only' : '')}
          </p>
        {/if}
      </section>
    {/key}
  {:else if $sheet.note}
    <p role="status" class="muted">{$sheet.note}</p>
  {/if}
{/snippet}

{#if home}
  {@render board(player && !original ? playerEntry(player) : entry, controls)}
{:else}
  {#snippet roomActions()}<DeviceActions {entry} />{/snippet}
  {@render board(entry, roomActions)}
{/if}

<style>
  .controls { display: grid; flex: none; gap: 8px; }
  .actions, .choices { display: flex; align-items: center; gap: 10px; }
  .choices { display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); }
  .controls .chip {
    min-height: 56px; min-width: 80px; flex: 1; padding: 0 12px;
    background: var(--selected); color: var(--on-selected);
    font: 500 19px/1.2 var(--font); touch-action: pan-y; white-space: normal;
  }
  .controls .chip:disabled, .slider[aria-disabled='true'] { opacity: .6; cursor: default; }
  .controls .chip:focus-visible, .slider:focus-visible { outline: 3px solid var(--primary); outline-offset: 2px; }
  .slider { display: flex; align-items: center; min-height: 64px; flex: 8; margin-inline: 18px; cursor: pointer; touch-action: none; user-select: none; }
  .track { flex: 1; height: 16px; border-radius: 8px; background: var(--line); pointer-events: none; }
  .volume-fill { position: relative; display: block; --music-fill: attr(data-width %); width: var(--music-fill); height: 100%; border-radius: inherit; background: var(--primary); }
  .volume-fill::after {
    content: ''; position: absolute; top: 50%; right: -16px; width: 32px; height: 32px; margin-top: -16px;
    border-radius: 50%; background: var(--primary); box-shadow: 0 0 0 4px var(--surface);
  }
  .controls p { min-height: 24px; text-align: center; }
</style>
