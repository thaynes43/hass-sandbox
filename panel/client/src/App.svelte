<script lang="ts">
  import { EVERYDAY_LAYOUT } from './core/layout.ts'
  import { ROOMS, hrefFor } from './core/router.ts'
  import { paneKind, paneText, showsReadings, staleNotice } from './core/status.ts'
  import { clockFace } from './core/view-model.ts'
  import Icon from './shell/Icon.svelte'
  import ModuleSlot from './shell/ModuleSlot.svelte'
  import { ROUTE_MODULES } from './shell/registry.ts'
  import {
    arrange,
    closeTheme,
    detail,
    dismissLayers,
    editingRoom,
    goHome,
    now,
    openTheme,
    resetLayout,
    route,
    session,
    slotOrder,
    themeOpen,
    toggleArrange,
    undoArrange,
    version,
    view,
  } from './shell/runtime.ts'
  import Theme from './views/Theme.svelte'

  const live = session.state
  const versionState = version.state

  const dateFormat = new Intl.DateTimeFormat(undefined, { weekday: 'long', month: 'long', day: 'numeric' })

  // The picker covers the view's status pane. Keep its heading visible in
  // the header until the view has readings of its own again.
  const banner = $derived.by(() => {
    if ($themeOpen && ($live.denied || ($route.viewId !== null && !showsReadings($live, $route.viewId)))) {
      return paneText(paneKind($live), $route.label)[0]
    }
    return $view.viewId === $route.viewId ? staleNotice($live, $route.viewId) : null
  })
  const pickedLabel = $derived(EVERYDAY_LAYOUT.slots.find((slot) => slot.id === $arrange.picked)?.label)
  // Keep room for a connection notice even when a card is selected.
  const hint = $derived(pickedLabel ? `Tap the card to swap with ${pickedLabel}.` : 'Tap two cards to swap them.')

  // Back, Escape and a second tap on Theme all close the picker and hand focus back to the Theme button.
  function shutTheme(): void {
    closeTheme()
    document.getElementById('theme-open')?.focus()
  }

  // Only what the handlers read of a click and of a key press.
  interface Tap {
    button: number
    metaKey: boolean
    ctrlKey: boolean
    shiftKey: boolean
    altKey: boolean
    preventDefault: () => void
  }
  interface Press {
    key: string
    repeat: boolean
    defaultPrevented: boolean
  }

  // A click with a modifier or another button opens the link's own address elsewhere. It is left to the browser.
  function plain(event: Tap): boolean {
    return event.button === 0 && !(event.metaKey || event.ctrlKey || event.shiftKey || event.altKey)
  }

  // Home always lands on a bare Home. On Home the address does not change, so nothing else would close the layers.
  function tapHome(event: Tap): void {
    if (plain(event) && $route.kind === 'home') dismissLayers()
  }

  // The dock works like a switcher: the room on screen closes back to Home, from its detail too.
  // Any other room is a plain link, and the address change opens it.
  function tapRoom(event: Tap, slug: string): void {
    if (!plain(event) || $route.slug !== slug) return
    event.preventDefault()
    goHome()
  }

  // Escape closes the top layer only: the picker, then a detail, then Arrange or the room.
  // A held key repeats, and a repeat closes nothing more.
  function onkeydown(event: Press): void {
    if (event.key !== 'Escape' || event.repeat || event.defaultPrevented) return
    dismiss()
  }

  function dismiss(): void {
    if ($themeOpen) shutTheme()
    else if ($detail) detail.set(null)
    else if ($editingRoom) editingRoom.set(false)
    else if ($arrange.on) toggleArrange()
    else if ($route.kind === 'room') {
      document.querySelector<globalThis.HTMLElement>('.rail [aria-current]')?.focus({ preventScroll: true })
      goHome()
    }
  }
</script>

<svelte:window {onkeydown} />

<div class="frame">
  <header class="line">
    <div class="row">
      <span class="clock" data-testid="clock">{clockFace($now)}</span>
      <span class="date muted" data-testid="date">{dateFormat.format($now)}</span>
    </div>
    {#if banner}
      <div class="banner warn" class:grow={!$arrange.on} class:beside={$arrange.on} role="status" data-testid="stale-banner">
        <Icon name="alert" /><span class="grow clamp2">{banner}</span>
      </div>
    {/if}
    {#if $arrange.on}
      <div class="banner tint grow" role="status" data-testid="arrange-bar">
        <span class="grow clamp2">{hint}</span>
        <button type="button" class="chip" data-testid="arrange-undo" disabled={$arrange.undo.length === 0} onclick={undoArrange}>
          <Icon name="undo" />Undo
        </button>
        <button type="button" class="chip" data-testid="arrange-reset" onclick={resetLayout}>Reset</button>
      </div>
    {:else if !banner}
      <span class="grow"></span>
    {/if}
    <div class="row">
      {#if $versionState.updateAvailable}
        <span class="chip">Update ready</span>
      {/if}
      {#if $route.kind === 'home' && !$themeOpen}
        <button
          type="button"
          class="chip"
          class:primary={$arrange.on}
          data-testid="arrange"
          aria-pressed={$arrange.on}
          onclick={toggleArrange}
        >
          <Icon name={$arrange.on ? 'check' : 'swap'} />{$arrange.on ? 'Done' : 'Arrange'}
        </button>
      {/if}
      {#if !$arrange.on}
        <button
          type="button"
          class="chip"
          id="theme-open"
          data-testid="theme-open"
          aria-expanded={$themeOpen}
          aria-controls={$themeOpen ? 'theme' : undefined}
          onclick={$themeOpen ? shutTheme : openTheme}
        >
          <Icon name="palette" />Theme
        </button>
      {/if}
      <a
        class="chip"
        href={hrefFor('home')}
        data-testid="nav-home"
        aria-current={$route.kind === 'home' ? 'page' : undefined}
        onclick={tapHome}
      >
        <Icon name="home" />Home
      </a>
      <a
        class="chip icon"
        href={hrefFor('diagnostics')}
        data-testid="nav-diagnostics"
        aria-label="Diagnostics"
        aria-current={$route.kind === 'diagnostics' ? 'page' : undefined}
        onclick={closeTheme}
      >
        <Icon name="panel" />
      </a>
    </div>
  </header>

  <main class:theming={$themeOpen}>
    <!-- Keep the shape of the arranged Home without retaining a second view or its readings. -->
    {#if $route.kind === 'room' && $live.available && !$live.stale && !$live.denied}
      <div class="home" data-backdrop inert aria-hidden="true">
        {#each $slotOrder as id, place (id)}
          <div class="card place" data-place={place}>
            <Icon name={id} />
            <span>{EVERYDAY_LAYOUT.slots.find((slot) => slot.id === id)?.label}</span>
          </div>
        {/each}
        {#each EVERYDAY_LAYOUT.fixed as slot (slot.id)}
          <div class="card place" data-keep={slot.id}></div>
        {/each}
      </div>
    {/if}
    {#if $route.kind === 'room' || $detail}
      <button type="button" class="scrim" tabindex="-1" aria-label="Dismiss" onclick={dismiss}></button>
      {#if !$detail}
        <button type="button" class="chip icon close" aria-label="Close" onclick={dismiss}>×</button>
      {/if}
    {/if}
    {#key $route.id}
      <ModuleSlot slotId={$route.id} label={$route.label} load={ROUTE_MODULES[$route.kind]} />
    {/key}
    {#if $themeOpen}
      <Theme onclose={shutTheme} />
    {/if}
  </main>

  <nav class="rail" aria-label="Rooms" data-testid="rail">
    {#each ROOMS as [slug, label] (slug)}
      <a
        href={hrefFor(`rooms/${slug}`)}
        data-testid="nav-{slug}"
        aria-current={$route.slug === slug ? 'page' : undefined}
        title={$route.slug === slug ? 'Open. Select again to go Home.' : undefined}
        onclick={(event) => tapRoom(event, slug)}
      >
        <span><Icon name={slug} /></span>
        {label}
      </a>
    {/each}
  </nav>
</div>
