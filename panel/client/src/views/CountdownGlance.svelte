<script lang="ts">
  import { sceneAt, type Scene } from '../core/countdown-view.ts'
  import { detail, movieDeadline, now } from '../shell/runtime.ts'
  import Carousel from './Carousel.svelte'
  import CountdownWords from './CountdownWords.svelte'

  // The whole Timers card while no timer runs: the family's countdowns as their pictures.
  let { scenes, count }: { scenes: readonly Scene[]; count: number } = $props()

  // A turn holds its countdown for a while. Then the card follows the publisher again.
  let held: { key: string; until: number } | undefined = $state.raw()
  const at = $derived(sceneAt(scenes, held && $now < held.until ? held.key : undefined))
</script>

<div class="card group scenes" data-slot="home.timers" data-testid="group-timers" data-count={count}>
  <Carousel slides={scenes} {at} icon="countdown" label="Countdown"
    turn={(_, to) => { if (to) held = { key: to.key, until: movieDeadline() } }}
    tap={() => { if (!$detail) detail.set({ title: 'Countdown', group: 'countdown' }) }}>
    {#snippet children({ row })}
      <CountdownWords {row} />
    {/snippet}
  </Carousel>
</div>

<style>
  /* The picture covers the card up to its edge. */
  .scenes > :global(.deck) { position: relative; flex: none; height: calc(100% + 2 * var(--pad)); margin: calc(-1 * var(--pad)); }
  .scenes :global(.deck-slide) { container-type: size; grid-template: 100% / 100%; }
  .scenes :global(.deck-slide > *) { grid-area: 1 / 1; }
  .scenes :global(.deck-bar) { position: absolute; inset: auto 0 5px; justify-content: center; pointer-events: none; }
  .scenes :global(.deck-dots) { flex: none; }
  .scenes :global(.deck-dots > span) { width: 6px; height: 6px; background: #fff; opacity: .4; }
  .scenes :global(.deck-dots > .on) { opacity: .9; }
  .scenes :global(.deck-step) { display: none; }
</style>
