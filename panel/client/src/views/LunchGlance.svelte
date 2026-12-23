<script lang="ts">
  import type { LunchGlance } from '../core/school-view.ts'

  let { card }: { card: LunchGlance } = $props()

  let board = $state.raw<globalThis.HTMLSpanElement>()

  // Both menus show whole from across the room. Take the largest type that fits with
  // a line for each dish, then the largest with the school and its dishes in one run,
  // in small steps. Only a menu too long for the smallest one scrolls, with its arrow.
  $effect(() => {
    if (!board || !card.rows) return
    const root = board
    const ports = [...root.querySelectorAll<globalThis.HTMLSpanElement>('.meal-scroll')]
    const over = (node: globalThis.HTMLElement) => node.scrollHeight > node.clientHeight + 1
    function mark() {
      for (const node of ports) {
        const overflow = over(node)
        node.toggleAttribute('data-meal-overflow', overflow)
        node.closest('.meal-school')?.toggleAttribute('data-more', overflow && node.scrollTop + node.clientHeight < node.scrollHeight - 1)
      }
    }
    function fit() {
      for (const node of ports) node.removeAttribute('data-meal-overflow')
      for (let attempt = 0; attempt < 10; attempt++) {
        root.toggleAttribute('data-run', attempt > 3)
        root.style.setProperty('--step', String(attempt % 4 + (attempt > 7 ? 4 : 0)))
        if (!ports.some(over)) break
      }
      mark()
    }
    const observer = new globalThis.ResizeObserver(fit)
    observer.observe(root)
    // The menu text also changes size with a late font or a corrected dish.
    for (const node of ports) {
      observer.observe(node.firstElementChild!)
      node.addEventListener('scroll', mark, { passive: true })
    }
    return () => {
      observer.disconnect()
      for (const node of ports) node.removeEventListener('scroll', mark)
    }
  })

  /** A dish number, and the line after it. */
  const dish = (line: string) => /^(?:(\d+\.) )?([^]*)$/.exec(line)!
</script>

{#key card.mark}
  <span class="meal-board" bind:this={board} data-testid="lunch-scroll" data-date={card.date}>
    {#if card.out}
      <span class="meal-out">No lunch menus are listed yet</span>
    {:else}
      {#each card.rows as row, at (at)}
        <span class="meal-school" data-testid="lunch-school-section">
          <span class="meal-window">
            <!-- svelte-ignore a11y_no_noninteractive_tabindex (The menu is a keyboard-scrollable region.) -->
            <span class="meal-scroll" tabindex="0" role="region" aria-label="{row.title} menu" data-testid="lunch-menu-scroll">
              <span class="lunch-menu">
                <span class="lunch-school">{row.title}</span>
                {#each (row.menuLines ?? row.text).split('\n') as line, index (index)}
                  {@const [, number, text] = dish(line)}
                  <span class:quiet={/^(Includes: |No menu |Menu )/.test(line)}>{#if number}<span class="number">{number}</span>&nbsp;{/if}{text}</span>
                {/each}
              </span>
            </span>
            <span class="meal-cue" aria-hidden="true">↓</span>
          </span>
        </span>
      {/each}
    {/if}
  </span>
{/key}

<style>
  /* From 18 to 13 px at 1080 lines and from 14 to 10 px at 720. */
  .meal-board {
    --meal-line: 1.22em;
    display: grid;
    grid-auto-rows: auto;
    flex: 1 1 auto;
    min-height: 0;
    gap: clamp(2px, 1.1vh - 6px, 6px);
    font-size: calc(6px + 1.11vh - var(--step, 0) * (0.4px + 0.0556vh));
    line-height: var(--meal-line);
    text-align: left;
  }
  /* Rows share the height, and a short menu gives the lines it does not need to a longer one. */
  .meal-school { display: grid; grid-template-rows: minmax(0, 1fr); min-height: 0; }
  .meal-school + .meal-school { border-top: 1px solid var(--line); padding-top: clamp(1px, 1.1vh - 7px, 5px); }
  .lunch-school, .number { color: var(--primary); font-weight: 550; }
  .meal-cue { display: none; position: absolute; right: 0; bottom: 0; color: var(--primary); font-weight: 550; }
  .meal-school:global([data-more]) .meal-cue { display: block; }
  .meal-window { position: relative; min-height: 0; overflow: hidden; }
  .meal-scroll { --snap-step: menu; display: block; max-height: round(down, 100%, var(--meal-line)); overflow-y: auto; overscroll-behavior: contain; touch-action: pan-y; scrollbar-width: none; }
  .meal-scroll:global([data-meal-overflow]) { padding-right: 1.1em; }
  .meal-scroll:focus-visible { outline: 1px solid var(--primary); outline-offset: -1px; }
  .meal-board .meal-school .lunch-menu { display: grid; font: inherit; line-height: var(--meal-line); overflow-wrap: anywhere; }
  .meal-board:global([data-run]) { --meal-line: 1.17em; }
  .meal-board:global([data-run]) .lunch-menu { display: block; }
  .lunch-menu > span { margin-right: 0.35em; }
  .quiet, .meal-out { color: var(--muted); }
  .meal-out { align-self: center; justify-self: center; }
</style>
