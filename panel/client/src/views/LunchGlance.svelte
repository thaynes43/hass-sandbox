<script lang="ts">
  import type { LunchGlance } from '../core/school-view.ts'

  let { card }: { card: LunchGlance } = $props()

  let board = $state.raw<globalThis.HTMLSpanElement>()

  // Only longer menus need a scroll cue. Check again after a font or feed change.
  $effect(() => {
    if (!board) return
    const ports = board.querySelectorAll<globalThis.HTMLSpanElement>('.meal-scroll')
    function mark() {
      for (const node of ports) {
        const overflow = node.scrollHeight > node.clientHeight + 1
        node.toggleAttribute('data-meal-overflow', overflow)
        node.closest('.meal-school')?.toggleAttribute('data-more', overflow && node.scrollTop + node.clientHeight < node.scrollHeight - 1)
      }
    }
    const observer = new globalThis.ResizeObserver(mark)
    for (const node of ports) {
      observer.observe(node)
      observer.observe(node.firstElementChild!)
      node.addEventListener('scroll', mark, { passive: true })
    }
    return () => {
      observer.disconnect()
      for (const node of ports) node.removeEventListener('scroll', mark)
    }
  })
</script>

{#key card.mark}
  <span class="meal-board" bind:this={board} data-testid="lunch-scroll" data-date={card.date}>
    <span class="meal-date">
      <span data-testid="lunch-date">{card.heading}</span>
      {#if card.stale}<span class="meal-stale" data-testid="lunch-stale">Stale</span>{/if}
    </span>
    <span class="meal-schools">
      {#each card.rows as row, at (at)}
        <span class="meal-school" data-testid="lunch-school-section">
          <span class="meal-heading">
            <span class="lunch-school">{row.title}</span>
            <span class="meal-cue" aria-hidden="true">↓</span>
          </span>
          <span class="meal-window">
            <!-- svelte-ignore a11y_no_noninteractive_tabindex (The menu is a keyboard-scrollable region.) -->
            <span class="meal-scroll" tabindex="0" role="region" aria-label="{row.title} menu" data-testid="lunch-menu-scroll">
              <span class="lunch-menu">{row.menuLines ?? row.text}</span>
            </span>
          </span>
        </span>
      {/each}
    </span>
  </span>
{/key}

<style>
  .meal-board {
    --meal-line: clamp(13px, round(nearest, 1.65vh, 1px), 18px);
    display: flex;
    flex: 1 1 auto;
    flex-direction: column;
    min-height: 0;
    gap: 5px;
    font-size: clamp(11px, 1.35vh, 15px);
    line-height: var(--meal-line);
    text-align: left;
  }
  .meal-date { display: flex; flex: none; align-items: center; justify-content: space-between; gap: 8px; color: var(--muted); }
  .meal-stale { padding: 0 6px; border-radius: var(--pill); background: var(--error); color: var(--on-error); }
  .meal-schools { display: grid; grid-auto-rows: minmax(0, 1fr); flex: 1 1 auto; min-height: 0; gap: 6px; }
  .meal-school { display: grid; grid-template-rows: auto minmax(0, 1fr); min-height: 0; gap: 2px; }
  .meal-school + .meal-school { border-top: 1px solid var(--line); padding-top: 5px; }
  .meal-heading { display: flex; justify-content: space-between; gap: 6px; align-items: baseline; }
  .meal-board .meal-school .lunch-school { flex: 1; margin: 0; color: var(--primary); font: inherit; font-weight: 550; line-height: var(--meal-line); }
  .meal-cue { visibility: hidden; color: var(--muted); }
  .meal-school:global([data-more]) .meal-cue { visibility: visible; }
  .meal-window { container-type: size; min-height: 0; overflow: hidden; }
  .meal-scroll { --snap-step: menu; display: block; height: max(var(--meal-line), round(down, 100cqh, var(--meal-line))); overflow-y: auto; overscroll-behavior: contain; touch-action: pan-y; scrollbar-width: thin; scrollbar-color: var(--line) transparent; line-height: var(--meal-line); }
  .meal-scroll:focus-visible { outline: 1px solid var(--primary); outline-offset: -1px; }
  .meal-board .meal-school .lunch-menu { display: block; flex: none; font: inherit; line-height: var(--meal-line); white-space: pre-line; overflow-wrap: anywhere; }
  @media (max-height: 850px) {
    /* Reserve the right of the heading for the date, except in Arrange. */
    :global(button:not([data-arr])) > .meal-board { margin-block: calc(-1 * var(--badge)) -2px; }
    .meal-date { margin-left: auto; max-width: 70%; }
    .meal-board, .meal-schools { gap: 2px; }
    .meal-school { gap: 0; }
    .meal-school + .meal-school { padding-top: 1px; }

    /* Let short menus yield their spare lines to longer ones. */
    .meal-schools { grid-auto-rows: auto; }
    .meal-window { container-type: normal; }
    .meal-window .meal-scroll { height: auto; max-height: round(down, 100%, var(--meal-line)); }
  }
</style>
