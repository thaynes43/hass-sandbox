<script lang="ts">
  import Icon from '../shell/Icon.svelte'
  import { assistant } from '../shell/runtime.ts'
  import MusicAssistant from './MusicAssistant.svelte'

  // The only way into Music Assistant: a tap, with the address the gateway gave this display.
  let { url }: { url?: string } = $props()
</script>

<button type="button" class="launch" data-testid="music-launch" disabled={!url}
  onclick={() => url && assistant.set({ View: MusicAssistant, url })}>
  <Icon name="music" /><span><span>Launch</span> Music Assistant</span>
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
  .launch:disabled { opacity: .5; }
  .launch:focus-visible { outline: 3px solid var(--primary); outline-offset: -4px; }
  .launch :global(svg) { width: 22px; height: 22px; }
  @container speaker (height < 130px) {
    .launch { justify-content: flex-start; padding-inline: 12px; font-size: 13px; text-align: left; }
    .launch > span { width: min-content; }
    .launch > span > span { position: absolute; clip-path: inset(50%); }
  }
  @container speaker (height < 80px) or (width < 240px) {
    .launch { padding-inline: 13px; }
    .launch > span { position: absolute; clip-path: inset(50%); }
  }
</style>
