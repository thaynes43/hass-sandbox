<script module lang="ts">
  const KNOWN = 'panel.music-sign-in'
  // Where the browser keeps nothing, it is known until the page loads anew.
  let known = false
</script>

<script lang="ts">
  import { onMount, tick } from 'svelte'
  import Icon from '../shell/Icon.svelte'
  import { assistant, detail, storage } from '../shell/runtime.ts'

  // It stays until someone leaves it, also while the screen is off. Unmounting ends the
  // frame and everything in it, so nothing of it runs behind Home.
  let { url }: { url: string } = $props()
  let back: globalThis.HTMLButtonElement
  // The panel cannot see whether someone is signed in. So each display says how, until it is told that this is known.
  let help = $state.raw(!known && !storage()?.getItem(KNOWN))
  const close = () => assistant.set(null)

  onMount(() => {
    const opener = document.activeElement as globalThis.HTMLElement
    back.focus()
    return () => void tick().then(() => opener.focus({ preventScroll: true }))
  })
  function explain(next: boolean) {
    help = next
    if (next) return
    known = true
    try {
      storage()?.setItem(KNOWN, '1')
    } catch { /* This display only forgets it. */ }
  }
  function onkeydown(event: globalThis.KeyboardEvent) {
    if (event.key !== 'Escape' || event.repeat || event.defaultPrevented) return
    event.preventDefault()
    close()
  }
</script>

<svelte:document {onkeydown} />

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
    <button type="button" class="help" data-testid="music-help" aria-expanded={help} onclick={() => explain(!help)}>Trouble signing in?</button>
  </div>
  {#if help}
    <div class="why" data-testid="music-why">
      <p>
        <span class="lead">Sign in here with a Music Assistant name and password.</span>
        “Sign in with Home Assistant” only works in a normal browser, for example on your phone.
        No password yet? Sign in there, then open Profile, Security, Change password.
        An administrator can also set one under User management.
      </p>
      <button type="button" class="chip" data-testid="music-known" onclick={() => explain(false)}>Got it</button>
    </div>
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
  .why { display: flex; align-items: center; gap: 18px; padding: 4px 1.05vw 12px; font: var(--detail); }
  .why p { flex: 1; text-wrap: balance; }
  .lead { display: block; margin-bottom: 4px; font: var(--title); }
  .why .chip { padding-inline: 22px; }
  iframe { flex: 1; width: 100%; min-height: 0; border: 0; }
</style>
