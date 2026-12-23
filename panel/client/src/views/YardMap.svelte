<script lang="ts">
  import type { DeviceControls } from '../core/device-controls.ts'
  import type { Entry } from '../core/view-model.ts'
  import { detail } from '../shell/runtime.ts'
  import { devicePress } from './device-press.ts'
  import { tileHold } from './room-gestures.ts'
  import Photo from './Photo.svelte'

  let { entries, controls, revision }: { entries: readonly Entry[]; controls?: DeviceControls; revision: string } = $props()

  const { press, move, cancel, keyPress, invoke } = devicePress()
  const hold = tileHold()
  $effect(() => hold.stop)

  // The map has no captions, so one line reports a pending or refused change.
  const report = $derived.by(() => {
    for (const entry of entries) {
      const power = controls?.power(entry)
      if (power?.pending || power?.note) return `${entry.label} · ${power.pending ? 'Updating…' : power.note}`
    }
    return ''
  })
  const open = (entry: Entry) => detail.set({ title: entry.label, key: entry.key })
  /** Tap toggles as on the original map. Without that grant it opens details. */
  function tap(entry: Entry): (() => void) | undefined {
    const power = controls?.power(entry)
    return power?.enabled ? power.invoke : power?.pending ? undefined : () => open(entry)
  }
</script>

<div class="yard">
  <Photo yard {revision} />
  {#each entries as entry (entry.key)}
    {@const power = controls?.power(entry)}
    <button
      type="button"
      data-yard={entry.yard}
      data-state={entry.state === 'on' || entry.state === 'off' ? entry.state : 'unknown'}
      aria-label={entry.label + ', ' + (entry.state || 'unavailable')}
      aria-pressed={power?.enabled ? entry.state === 'on' : undefined}
      aria-busy={power?.pending}
      onpointerdown={event => {
        const { currentTarget } = event
        press(event, tap(entry))
        hold.down(event, () => open(entry), () => cancel({ currentTarget } as unknown as globalThis.Event))
      }}
      onpointermove={event => { move(event); hold.move(event) }}
      onpointerup={hold.stop}
      onpointercancel={event => { cancel(event); hold.stop() }}
      onblur={event => { cancel(event); hold.stop() }}
      onkeydown={event => keyPress(event, tap(entry))}
      oncontextmenu={event => hold.menu(event, () => open(entry))}
      onclick={event => invoke(event, tap(entry))}
    ></button>
  {/each}
  {#if report}<p class="yard-note" role="status">{report}</p>{/if}
</div>

<style>
  button { touch-action: pan-y; user-select: none; -webkit-touch-callout: none; }
  button[aria-busy='true'] { border-style: dashed; }
  .yard-note { position: absolute; left: 50%; bottom: 8px; translate: -50% 0; margin: 0; padding: 6px 14px; border-radius: var(--pill);
    background: var(--surface); color: var(--ink); font-size: 15px; pointer-events: none; }
</style>
