<script lang="ts">
  import type { Entry } from '../core/view-model.ts'
  import { controls } from '../shell/controls.ts'
  import { volumeDrag } from './volume-drag.ts'

  // Shown only for a granted speaker with a usable level. DeviceActions, beside it, reports the outcome.
  let { entry }: { entry: Entry } = $props()
  const volume = $derived($controls?.volume(entry))
  let draft = $state.raw<number | null>(null)
  const drag = volumeDrag(value => draft = value)
  const shown = $derived(draft ?? volume?.value ?? 0)
  $effect(() => drag.sync(entry, volume))
</script>

{#if volume}
  <div class="slider" role="slider" tabindex="0" data-testid="volume-slider"
    aria-label="Volume {entry.label}" aria-valuemin="0" aria-valuemax="100" aria-valuenow={shown} aria-valuetext="{shown}%"
    aria-disabled={!volume.enabled} aria-busy={volume.pending}
    onpointerdown={event => drag.down(event, entry, volume)} onpointermove={drag.move} onpointerup={drag.up}
    onpointercancel={drag.cancel} onlostpointercapture={drag.cancel} onblur={drag.cancel}
    onkeydown={event => drag.keydown(event, entry, volume)} onkeyup={drag.keyup}>
    <span class="track"><span class="fill" data-width={shown}></span></span>
  </div>
  <p class="hint muted" data-testid="volume-preview">{draft === null ? '' : `Release to set ${draft}%`}</p>
{/if}

<style>
  .slider { flex: none; display: flex; align-items: center; min-height: 64px; margin-inline: 16px; cursor: pointer; touch-action: none; user-select: none; }
  .slider:focus-visible { outline: 3px solid var(--primary); outline-offset: 2px; border-radius: var(--control); }
  .slider[aria-disabled='true'] { opacity: .6; cursor: default; }
  .track { flex: 1; height: 16px; border-radius: 8px; background: var(--line); pointer-events: none; }
  .fill { position: relative; display: block; width: attr(data-width %); height: 100%; border-radius: inherit; background: var(--primary); }
  .fill::after { content: ''; position: absolute; top: 50%; right: -16px; width: 32px; height: 32px; margin-top: -16px;
    border-radius: 50%; background: var(--primary); box-shadow: 0 0 0 4px var(--surface); }
  .hint { flex: none; min-height: 1.3em; margin: 0; }
</style>
