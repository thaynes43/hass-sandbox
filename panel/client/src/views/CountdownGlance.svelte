<script lang="ts">
  import { sceneAt, type Scene } from '../core/countdown-view.ts'
  import { detail, movieDeadline, now } from '../shell/runtime.ts'
  import Carousel from './Carousel.svelte'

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
    {#snippet children({ row: { title, subtitle, text, now: due, style } })}
      <span class="words" style:--size={style?.size} style:--title={style?.titleSize} style:--y={style?.position}
        style:--title-y={style?.titlePosition} style:--ink={style?.color}>
        <span class="scene-title"><span>{title}</span>{#if subtitle}<span class="scene-more">{subtitle}</span>{/if}</span>
        <span class="scene-left" class:glow={style?.shadow ?? true} class:due>{text}</span>
      </span>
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

  /* Sizes are set for a wall card of 440 by 247.5 pixels. --px is one of those here. */
  .words {
    --px: min(100cqw / 440, 100cqh / 247.5);
    position: relative;
    color: #fff;
    text-align: center;
    background: linear-gradient(#00000059, #0000001a 40%, #0000001a 60%, #00000073);
  }
  .scene-title, .scene-left { position: absolute; inset-inline: 0; text-transform: uppercase; }
  /* Without a saved place both declarations are void, and the title stays at the top. */
  .scene-title {
    top: calc(var(--title-y) * 1%);
    translate: 0 calc(var(--title-y) * 0% - 50%);
    padding: calc(14 * var(--px)) calc(18 * var(--px)) calc(10 * var(--px));
    font-size: max(13px, calc(var(--title, 24) * var(--px)));
    font-weight: 800;
    line-height: 1.2;
    letter-spacing: calc(2 * var(--px));
    text-shadow: 2px 2px 8px #000c;
  }
  .scene-title > span { display: block; }
  .scene-title > .scene-more { margin-top: calc(4 * var(--px)); font-size: max(12px, calc(16 * var(--px))); font-weight: 600; text-transform: none; letter-spacing: normal; opacity: .85; }
  .scene-left {
    /* A time saved low on the card stays clear of the dots under it. */
    top: calc(var(--y, 70) * (1% - .14px));
    translate: 0 -50%;
    color: var(--ink, #ffd24a);
    font-size: calc(var(--size, 50) * var(--px));
    font-weight: 1000;
    line-height: 1;
    letter-spacing: calc(4 * var(--px));
  }
  .glow {
    text-shadow: -3px -3px 6px #000000e6, 3px -3px 6px #000000e6, -3px 3px 6px #000000e6, 3px 3px 6px #000000e6,
      0 0 10px #ffd24ae6, 0 0 22px #ffa028b3, 0 0 32px #ff781480;
  }
  .due { animation: due 1.5s ease-in-out infinite; }
  @keyframes due { 50% { opacity: .7; transform: scale(1.05); } }
  @media (prefers-reduced-motion: reduce) { .due { animation: none; } }
</style>
