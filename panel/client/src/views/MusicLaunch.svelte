<script lang="ts">
  import { onDestroy } from 'svelte'
  import Icon from '../shell/Icon.svelte'
  import { assistant } from '../shell/runtime.ts'

  // The only way into Music Assistant: a tap, with the address the gateway gives this display.
  let { address, wake }: { address: () => string | undefined | Promise<string | undefined>; wake?: () => void } = $props()
  let here = true
  let opening = $state.raw(false)
  let failed = $state.raw(false)
  onDestroy(() => { here = false })

  // The page itself loads with the tap: Home has no use for it before. Meanwhile the card can
  // go and the display can lose the address, so both are asked last.
  async function open() {
    if (opening) return
    opening = true
    failed = false
    try {
      const View = await import('./MusicAssistant.svelte').then(module => module.default)
      const url = await address()
      if (here && url) assistant.set({ View, url })
      failed = !url
    } catch {
      failed = true
    }
    opening = false
  }
</script>

<button type="button" class="launch" data-testid="music-launch" aria-busy={opening} onpointerdown={wake} onclick={open}>
  <Icon name="music" />{#if failed}Not available. Try again.{:else}<span><span>Launch</span> Music Assistant</span>{/if}
</button>

<style>
  .launch {
    display: flex;
    align-items: center;
    justify-content: center;
    gap: .5em;
    grid-area: 2 / 2;
    min-width: 0;
    min-height: 48px;
    padding-inline: 16px;
    border: 3px solid transparent;
    border-inline: 0;
    border-radius: var(--pill);
    background: var(--selected) padding-box;
    color: var(--on-selected);
    font: 500 max(15px, 1em)/1.15 var(--font);
  }
  .launch:active:enabled { background-color: var(--primary); color: var(--on-primary); }
  .launch[aria-busy='true'] { background-color: var(--primary); color: var(--on-primary); }
  .launch:focus-visible { outline: 3px solid var(--primary); outline-offset: -4px; }
  .launch :global(svg) { width: 22px; height: 22px; }
  @container speaker (height < 130px) {
    .launch { align-self: center; justify-content: flex-start; padding-inline: 12px; font-size: 13px; text-align: left; }
    .launch > span { width: min-content; }
    .launch > span > span { position: absolute; clip-path: inset(50%); }
  }
  @container speaker (height < 80px) or (width < 240px) {
    .launch { padding-inline: 13px; }
    .launch > span { position: absolute; clip-path: inset(50%); }
  }
</style>
