<script lang="ts">
  import { bindGrants } from '../core/device-grants.ts'
  import type { DeviceControls } from '../core/device-controls.ts'
  import type { Entry } from '../core/view-model.ts'
  import { controlStore } from '../shell/control-store.ts'
  import { devicePress } from './device-press.ts'

  // Home and the detail sheets share a grant check. Mounting this button
  // never loads a sheet or sends a command.
  let { entry, report }: { entry: Entry; report: (note?: string) => void } = $props()
  const controls = controlStore<Pick<DeviceControls, 'playback'>>(bindGrants)
  const action = $derived($controls?.playback(entry))
  // Leave the command handle here and clear the card's note when the button unmounts.
  $effect(() => {
    report(action?.note)
    return () => report()
  })
  const { press, move, cancel, keyPress, invoke } = devicePress()
</script>

{#key entry.key}
{#if action}
  <button type="button" class="playback" data-testid="music-toggle" data-operation={action.operation}
    aria-label="{action.operation === 'pause' ? 'Pause' : 'Play'} {entry.label}"
    disabled={!action.enabled} aria-busy={action.pending}
    onpointerdown={event => press(event, action?.invoke)} onpointermove={move} onpointercancel={cancel} onblur={cancel}
    onkeydown={event => keyPress(event, action?.invoke)} onclick={event => invoke(event, action?.invoke)}>
  </button>
  <span class="told" role="status">{action.pending ? 'Updating…' : action.note}</span>
{/if}
{/key}

<style>
  .playback {
    position: relative;
    display: grid;
    grid-area: 1 / 1;
    place-items: center;
    place-self: center end;
    width: 56px;
    height: 56px;
    margin-right: 14px;
    border-radius: 50%;
    background: var(--selected);
    color: var(--on-selected);
    touch-action: manipulation;
  }
  .playback:disabled { opacity: 0.6; }
  .playback:focus-visible { outline: 3px solid var(--primary); outline-offset: 2px; }
  .playback::before { content: ''; width: 20px; height: 22px; background: currentColor; }
  [data-operation='play']::before { margin-left: 4px; clip-path: polygon(0 0, 100% 50%, 0 100%); }
  [data-operation='pause']::before { background: none; border-inline: 7px solid; box-sizing: border-box; }
  .told { position: absolute; clip-path: inset(50%); }
</style>
