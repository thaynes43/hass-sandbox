<script lang="ts">
  import type { Countdown } from '../core/view-model.ts'

  // A countdown's title and time over its picture, where and how the household put them.
  // It fills a box that is a size container, on Home and in the sheet alike.
  let { row }: { row: Pick<Countdown, 'title' | 'subtitle' | 'text' | 'style'> } = $props()
  const { title, subtitle, text, style } = $derived(row)
</script>

<span class="words" style:--size={style?.size} style:--title-size={style?.titleSize} style:--y={style?.position}
  style:--title-y={style?.titlePosition} style:--time={style?.color}>
  <span class="scene-title"><span>{title}</span>{#if subtitle}<span class="scene-more">{subtitle}</span>{/if}</span>
  <span class="scene-left" class:glow={style?.shadow ?? true} class:due={/^\s*now\s*$/i.test(text)}>{text}</span>
</span>

<style>
  /* Sizes are set for a wall card of 440 by 247.5 pixels. --px is one of those here. A countdown without a saved
     style takes the values below, so no theme may have a property of the same name. */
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
    font-size: max(13px, calc(var(--title-size, 24) * var(--px)));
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
    color: var(--time, #ffd24a);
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
