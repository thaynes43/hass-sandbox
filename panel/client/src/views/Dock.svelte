<script lang="ts">
  import { ROOMS, hrefFor } from '../core/router.ts'
  import Icon from '../shell/Icon.svelte'
  import { route } from '../shell/runtime.ts'

  let { inert }: { inert: boolean } = $props()
</script>

<!-- Twelve rooms, always on screen. The short captions, tints and equal widths are the owner's choice. -->
<nav {inert} class="rail" aria-label="Rooms" data-testid="rail">
  {#each ROOMS as [slug, label] (slug)}
    <a
      href={hrefFor(`rooms/${slug}`)}
      data-testid="nav-{slug}"
      aria-current={$route.slug === slug ? 'page' : undefined}
    >
      <span><Icon name={slug} /></span>
      <span>{slug === 'bed-bath-beyond' ? 'Bed & Bath' : slug === 'driveway-garage' ? 'Drive & Garage' : label}</span>
    </a>
  {/each}
</nav>

<style>
  /* Global on purpose: a palette restyles the dock by the same names, and scoping would outrank it. */
  :global(.rail) {
    display: grid;
    grid-template-columns: repeat(12, minmax(0, 1fr));
    gap: clamp(5px, .55vw, 10px);
    border-radius: var(--card);
  }
  /* All twelve rooms use the same icon and caption tracks. */
  :global(.rail a) {
    --tint: #77c7a7;
    display: grid;
    grid-template-rows: auto auto;
    place-content: center;
    justify-items: center;
    gap: clamp(4px, .55vh, 6px);
    min-width: 0;
    min-height: 54px;
    padding: 4px 3px;
    border: 1px solid color-mix(in srgb, var(--tint) 22%, var(--surface));
    border-radius: var(--radius);
    background: linear-gradient(165deg, color-mix(in srgb, var(--tint) 18%, var(--surface)), color-mix(in srgb, var(--tint) 8%, var(--surface)));
    font: 400 clamp(11px, .71vw, 14px)/1.2 var(--font);
    text-align: center;
    text-wrap: balance;
    overflow-wrap: normal;
  }
  :global(.rail a:nth-child(2)) { --tint: #e69b86; }
  :global(.rail a:nth-child(3)) { --tint: #a6d288; }
  :global(.rail a:nth-child(4)) { --tint: #99aff3; }
  :global(.rail a:nth-child(5)) { --tint: #dda4b6; }
  :global(.rail a:nth-child(6)) { --tint: #f0c481; }
  :global(.rail a:nth-child(7)) { --tint: #aca2ef; }
  :global(.rail a:nth-child(8)) { --tint: #7bc9de; }
  :global(.rail a:nth-child(9)) { --tint: #d09ccc; }
  :global(.rail a:nth-child(10)) { --tint: #a9adde; }
  :global(.rail a:nth-child(11)) { --tint: #81b3eb; }
  :global(.rail a:nth-child(12)) { --tint: #8bccc1; }
  :global(.rail span:first-child) {
    display: grid;
    place-items: center;
    width: 60px;
    height: clamp(32px, 3.7vh, 42px);
    border-radius: var(--pill);
  }
  :global(.rail a:not([aria-current]) span:first-child) { color: color-mix(in srgb, var(--tint) 60%, var(--ink)); }
  :global(.rail svg) { width: clamp(30px, 3.4vh, 38px); height: auto; }
  /* A press answers at once in the room's own tint. The strong blue is only the room that is open. */
  :global(.rail a:not([aria-current]):active) {
    background: color-mix(in srgb, var(--tint) 42%, var(--surface));
    border-color: var(--tint);
    transform: scale(.97);
  }
  :global(.rail a[aria-current]) { border-color: var(--primary); background: var(--selected); color: var(--on-selected); }
  :global(.rail a[aria-current] span:first-child) { background: var(--primary); color: var(--on-primary); }
  @media (hover: hover) and (pointer: fine) {
    :global(.rail a:not([aria-current]):hover) { border-color: var(--tint); }
  }
</style>
