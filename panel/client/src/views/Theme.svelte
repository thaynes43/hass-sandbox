<script lang="ts">
  import { onMount } from 'svelte'
  import { applyTheme, resolveTheme, type ThemeChoice } from '../core/theme.ts'
  import { MODES, PALETTES, themeLabel, saveTheme } from '../core/theme-choices.ts'
  import Icon from '../shell/Icon.svelte'
  import { storage, theme, themeKept } from '../shell/runtime.ts'
  // The dresses of the palettes that have one (core/theme.ts `dressed`). Their colors are in app.css;
  // the rest is here so that Home never loads it. App.svelte loads this file at startup when one is saved.
  import '../styles/glass.css'
  import '../styles/christmas.css'
  import '../styles/princess.css'

  let { onclose }: { onclose: () => void } = $props()

  function chooseTheme(change: Partial<ThemeChoice>): void {
    const next = resolveTheme({ ...theme.get(), ...change })
    theme.set(next)
    applyTheme(document.documentElement, next)
    themeKept.set(saveTheme(storage(), next))
  }

  // Focus starts on the palette in use, so a keyboard or a screen reader lands inside the picker.
  onMount(() => document.getElementById(`theme-${$theme.palette}`)?.focus())
</script>

<!--
  The picker takes the place of the view in main and the view stays mounted
  underneath, so its detail sheet, scroll position and readings are still there
  on Back. A swatch is drawn from the palette's own tokens, in the mode in use:
  it shows colors and corners only, never a reading.
-->
<section class="detail theme scroll" id="theme" data-testid="theme" aria-label="Theme">
  <div class="line">
    <button type="button" class="chip" data-testid="theme-close" onclick={onclose}>
      <Icon name="back" />Back
    </button>
    <h1 class="grow ell">Theme</h1>
    <span class="muted" data-testid="theme-current">{themeLabel($theme)}</span>
  </div>
  {#if !$themeKept}
    <p class="banner warn" role="status" data-testid="theme-unsaved">
      <Icon name="alert" /><span class="grow">This browser did not save the choice. It stays until the page is loaded again.</span>
    </p>
  {/if}

  <h2 id="theme-colors">Colors</h2>
  <div class="palettes" role="group" aria-labelledby="theme-colors">
    {#each PALETTES as palette (palette.id)}
      {@const picked = $theme.palette === palette.id}
      <button
        type="button"
        class="card stack pick"
        id="theme-{palette.id}"
        data-testid="theme-{palette.id}"
        aria-pressed={picked}
        onclick={() => chooseTheme({ palette: palette.id })}
      >
        <span class="swatch" data-palette={palette.id} aria-hidden="true">
          <span class="mini stack">
            <span class="bar"></span>
            <span class="bar short"></span>
            <span class="dots">
              <span class="dot accent"></span>
              <span class="dot chosen"></span>
              <span class="dot notice"></span>
            </span>
          </span>
          <span class="mini stack raised">
            <span class="bar"></span>
            <span class="bar short"></span>
          </span>
        </span>
        <span class="row">
          <span class="two grow">
            <span class="title ell">{palette.label}</span>
            <span class="muted ell">{palette.note}</span>
          </span>
          {#if picked}
            <span class="tag" aria-hidden="true"><Icon name="check" />Selected</span>
          {/if}
        </span>
      </button>
    {/each}
  </div>

  <h2 id="theme-modes">Light or dark</h2>
  <div class="modes" role="group" aria-labelledby="theme-modes">
    {#each MODES as mode (mode.id)}
      {@const picked = $theme.mode === mode.id}
      <button
        type="button"
        class="card row pick across"
        id="mode-{mode.id}"
        data-testid="mode-{mode.id}"
        aria-pressed={picked}
        onclick={() => chooseTheme({ mode: mode.id })}
      >
        <span class="badge shade" data-mode={mode.id} aria-hidden="true"><Icon name={mode.icon} /></span>
        <span class="two grow">
          <span class="title ell">{mode.label}</span>
          <span class="muted ell">{mode.note}</span>
        </span>
        {#if picked}
          <span class="tag" aria-hidden="true"><Icon name="check" />Selected</span>
        {/if}
      </button>
    {/each}
  </div>
</section>

<style>
  /*
   * An option is a card-sized button. The one in use has a border in the primary
   * color and says so in words, so it does not rely on color.
   */
  h2,
  .modes {
    flex: none;
  }

  .palettes,
  .modes {
    display: grid;
    grid-template-columns: repeat(3, minmax(0, 1fr));
    gap: var(--gap);
  }

  /* Seven palettes: four across, and each row as tall as its swatch and name need. On a small
   * screen the picker scrolls rather than squeeze a swatch. */
  .palettes {
    flex: 1 0 auto;
    grid-template-columns: repeat(4, minmax(0, 1fr));
  }

  .pick {
    border: 4px solid var(--surface);
  }

  .across {
    gap: var(--gap);
    min-height: 96px;
  }

  .pick[aria-pressed='true'] {
    border-color: var(--primary);
  }

  /* Inside the border, so the focus ring and the selected border never cover each other. */
  .pick:focus-visible {
    outline-offset: -12px;
  }

  .tag {
    display: flex;
    flex: none;
    align-items: center;
    gap: 6px;
  }

  /* A palette drawn from its own tokens: canvas, a card, a raised card and the accents. */
  .swatch {
    display: grid;
    flex: 1;
    grid-template-columns: minmax(0, 3fr) minmax(0, 2fr);
    gap: 10px;
    min-height: 96px;
    padding: 14px;
    border: 1px solid var(--line);
    border-radius: var(--card);
    /* The color only: a dress draws its own picture over the swatch (glass.css, christmas.css). */
    background-color: var(--canvas);
  }

  /* Liquid Glass's lit edge takes room, so its width is here; its colors come with its dress. */
  .swatch[data-palette='glass'] .mini:not(.raised) {
    border-width: 1px;
    border-style: solid;
  }

  .two {
    display: flex;
    flex-direction: column;
  }

  .mini {
    gap: 10px;
    padding: 14px;
    border-radius: var(--control);
    background: var(--surface);
  }

  .raised {
    background: var(--high);
  }

  .bar {
    flex: none;
    width: 72%;
    height: 12px;
    border-radius: var(--pill);
    background: var(--ink);
  }

  .short {
    width: 44%;
    background: var(--muted);
  }

  .dots {
    display: flex;
    gap: 10px;
    margin-top: auto;
  }

  /* Round at any width: a narrow swatch makes them smaller, never oval. */
  .dot {
    flex: 0 1 36px;
    aspect-ratio: 1;
    border-radius: var(--control);
    background: var(--primary);
  }

  .chosen {
    background: var(--selected);
  }

  .notice {
    background: var(--attention);
  }

  /* A mode drawn in that mode: the canvas and ink of the palette in use. */
  .shade {
    width: 56px;
    height: 56px;
    border: 1px solid var(--line);
    background: var(--canvas);
    color: var(--ink);
  }
</style>
