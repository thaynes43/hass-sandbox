<script lang="ts">
  import { onMount, tick } from 'svelte'
  import Icon from '../shell/Icon.svelte'
  import { assistant, detail } from '../shell/runtime.ts'

  // Unmounting ends the frame and everything in it, so nothing of it runs behind Home.
  let { url }: { url: string } = $props()
  let back: globalThis.HTMLButtonElement
  let help = $state.raw(false)
  let asking = $state.raw(false)
  let timer: ReturnType<typeof setTimeout> | undefined
  const close = () => assistant.set(null)

  // Touches inside another site's page never reach this one, so it cannot tell use from a page
  // left open. After half an hour it asks, and a minute without an answer returns to Home.
  function stay() {
    asking = false
    clearTimeout(timer)
    timer = setTimeout(() => {
      asking = true
      timer = setTimeout(close, 60_000)
    }, 1_800_000)
  }

  onMount(() => {
    const opener = document.activeElement as globalThis.HTMLElement
    back.focus()
    stay()
    return () => {
      clearTimeout(timer)
      void tick().then(() => opener.focus({ preventScroll: true }))
    }
  })
  function onkeydown(event: globalThis.KeyboardEvent) {
    if (event.key !== 'Escape' || event.repeat || event.defaultPrevented) return
    event.preventDefault()
    close()
  }
</script>

<svelte:document {onkeydown} onvisibilitychange={() => { if (document.hidden) close() }} />

<!--
  allow-same-origin keeps Music Assistant on its own origin, where it stores its sign-in.
  allow-forms lets its sign-in, playlist and settings forms submit. It cannot open
  windows or move this page. The page's frame-src admits no other address.
-->
<section class="assistant" aria-label="Music Assistant">
  <div class="line">
    <button type="button" class="chip primary" data-testid="music-return" bind:this={back} onclick={close}>
      <Icon name="back" />{$detail ? 'Back to Music' : 'Back to Home'}
    </button>
    <h2>Music Assistant</h2>
    {#if asking}
      <p role="status">Still in use? Closing in a minute.</p>
      <button type="button" class="chip primary" data-testid="music-stay" onclick={stay}>Keep open</button>
    {:else}
      <button type="button" class="help" data-testid="music-help" aria-expanded={help} onclick={() => help = !help}>Trouble signing in?</button>
    {/if}
  </div>
  {#if help}
    <p class="why" data-testid="music-why">
      Sign in with a Music Assistant name and password. “Sign in with Home Assistant” cannot open inside the panel.
      If you have no password, someone with admin access can set one in Music Assistant, under User management.
    </p>
  {/if}
  <iframe title="Music Assistant" sandbox="allow-scripts allow-same-origin allow-forms" referrerpolicy="no-referrer" src={url}></iframe>
</section>

<style>
  /* The bar stays outside the remote app, so the way back works even if the app does not load. */
  .assistant {
    position: fixed;
    inset: 0;
    z-index: 5;
    display: flex;
    flex-direction: column;
    background: var(--canvas);
  }
  :global(.frame:has(> .assistant) > :not(.assistant)) { visibility: hidden; }
  .line { gap: 18px; padding: 6px 1.05vw; }
  .line h2 { flex: 1; min-width: 0; }
  .chip { min-height: 52px; padding-inline: 14px 22px; }
  .help { min-height: 52px; padding-inline: 14px; color: var(--muted); font: var(--detail); }
  .help:active { color: var(--primary); }
  p { font: var(--detail); }
  .why { padding: 4px 1.05vw 12px; }
  iframe { flex: 1; width: 100%; min-height: 0; border: 0; }
</style>
