<script lang="ts">
  import { onMount } from 'svelte'
  import { applyTheme, resolveTheme, type ThemeChoice } from '../core/theme.ts'
  import { MODES, PALETTES, themeLabel, saveTheme } from '../core/theme-choices.ts'
  import Icon from '../shell/Icon.svelte'
  import { storage, theme, themeKept } from '../shell/runtime.ts'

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
        class="card pick"
        id="theme-{palette.id}"
        data-testid="theme-{palette.id}"
        aria-pressed={picked}
        onclick={() => chooseTheme({ palette: palette.id })}
      >
        <span class="swatch" data-palette={palette.id} aria-hidden="true">
          <span class="mini">
            <span class="bar"></span>
            <span class="bar short"></span>
            <span class="dots">
              <span class="dot accent"></span>
              <span class="dot chosen"></span>
              <span class="dot notice"></span>
            </span>
          </span>
          <span class="mini raised">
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
        class="card pick across"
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
