<script lang="ts">
  // The Board's display, read only: 132 cells in row order. A character is shown as written, and a to h is a colour.
  // A note says why the flaps are blank, so an empty board never looks like a broken one.
  let { frame: cells, note }: { frame?: string; note?: string } = $props()
  const frame = $derived(cells ?? ' '.repeat(132)) // A default in the line above would pull the proxy code into Home.
  const colors = ['red', 'orange', 'yellow', 'green', 'blue', 'violet', 'white', 'black']
  // Separate rows before speaking them so words never run together at a line break.
  const description = $derived(frame.match(/.{22}/g)?.join(' ').replace(/([a-h])\1*/g, (_, code: string) => ' ' + colors[code.charCodeAt(0) - 97] + ' ').trim() || note || 'Blank board')
</script>

<span class="vb" data-testid="board-frame" role="img" aria-label={description}>
  {#each frame as cell, at (at)}
    {@const color = /[a-h]/.test(cell)}
    <span data-color={color ? cell : undefined}>{color ? '' : cell}</span>
  {/each}{#if note}<span class="say">{note}</span>{/if}
</span>

<style>
  /*
   * The board as it hangs on the wall: 22 by 6 separate flaps with the frame showing between them.
   * A flap is 1.71 times as tall as wide, as the real one is. Its margin is half of each gap, so the
   * grid divides evenly and a point maps to its cell by proportion. Letters are drawn wide and then
   * narrowed with their flap, which makes them tall enough to read from across the room.
   * These rules are global because the editors draw single flaps of their own.
   */
  :global(.vb) {
    position: relative;
    display: grid;
    grid-template: repeat(6, auto) / repeat(22, auto);
    place-content: center;
    min-width: 0;
    container-type: inline-size;
  }
  :global(.group > .vb) { flex: 1; width: 100%; min-height: 0; container-type: size; }
  :global(.vb > span) {
    --flap: min(100cqw / 27.28, 100cqh / 12.78);
    display: grid;
    place-items: center;
    width: calc(var(--flap) * 1.35);
    height: calc(var(--flap) * 1.71);
    margin: calc(var(--flap) * 0.21) calc(var(--flap) * -0.055);
    transform: scaleX(0.74);
    border-radius: calc(var(--flap) * 0.13);
    background: #232426 linear-gradient(#fff1, #fff0 48%, #0006 48%, #0006 52%, #0001 52%);
    color: #fff;
    font: 620 calc(var(--flap) * 1.46) / 1 var(--font);
  }
  /* The note keeps one line where it fits and wraps inside the board where it does not, as on a half-width place,
   * where its sides narrow to keep it to two lines. */
  :global(.vb > .say) {
    position: absolute;
    top: 50%;
    left: 50%;
    width: max-content;
    height: auto;
    max-width: 90%;
    margin: 0;
    padding: 0.5em min(1em, 5cqw);
    transform: translate(-50%, -50%);
    border-radius: 2em;
    background: #101112;
    color: #e8eaf0;
    font: 500 clamp(14px, 1.7vh, 20px) / 1.2 var(--font);
    text-align: center;
    text-wrap: balance;
  }
  /* The colours of the real flaps. */
  :global(.vb > [data-color='a']) { background-color: #da291c; }
  :global(.vb > [data-color='b']) { background-color: #fa7400; }
  :global(.vb > [data-color='c']) { background-color: #fcb81b; }
  :global(.vb > [data-color='d']) { background-color: #1f9a44; }
  :global(.vb > [data-color='e']) { background-color: #2083d5; }
  :global(.vb > [data-color='f']) { background-color: #702f8a; }
  :global(.vb > [data-color='g']) { background-color: #fff; }
  :global(.vb > [data-color='h']) { background-color: #000; }

  /* On Home the card is the board's own frame. */
  :global(.home .group[data-slot='home.board']:has(> .vb)) { background: #101112; }
  :global(.home .group[data-slot='home.board']:has(> .vb):not([data-arr]) > .head) { display: none; }
  /* While arranging, its name, icon and outline are drawn on that black in the colors of the dark mode, in every theme. */
  :global(.home .group[data-slot='home.board']:has(> .vb)[data-arr]) { color-scheme: dark; }
</style>
