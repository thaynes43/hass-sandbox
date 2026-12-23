<script lang="ts">
  import { tick } from 'svelte'
  import { EVERYDAY_LAYOUT } from './core/layout.ts'
  import { ROOMS, hrefFor } from './core/router.ts'
  import { bannerText, paneKind, paneText, showsReadings, staleNotice } from './core/status.ts'
  import { clockFace } from './core/view-model.ts'
  import Icon from './shell/Icon.svelte'
  import ModuleSlot from './shell/ModuleSlot.svelte'
  import { ROUTE_MODULES } from './shell/registry.ts'
  import {
    arrange,
    assistant,
    closeTheme,
    detail,
    dismissLayers,
    editingRoom,
    goHome,
    homeView,
    now,
    openTheme,
    resetLayout,
    route,
    session,
    themeOpen,
    toggleArrange,
    undoArrange,
    version,
    view,
  } from './shell/runtime.ts'
  // Keep the editor off the cold Home path. A late import can never reopen it.
  let Theme = $state.raw<typeof import('./views/Theme.svelte').default>()
  let themeFailed = $state(false)
  $effect(() => {
    if (!$themeOpen || Theme) return
    let active = true
    themeFailed = false
    void import('./views/Theme.svelte').then(
      module => { if (active) Theme = module.default },
      () => { if (active) themeFailed = true },
    )
    return () => { active = false }
  })

  const live = session.state
  const versionState = version.state
  const cctv = $derived($route.kind === 'home' && $detail?.group === 'cameras' && !$detail.key)
  const popup = $derived($route.kind === 'room' || !!$detail)

  const dateFormat = new Intl.DateTimeFormat(undefined, { weekday: 'long', month: 'long', day: 'numeric' })

  // The picker covers the view's status pane. Keep its heading visible in
  // the header until the view has readings of its own again.
  const banner = $derived.by(() => {
    if ($themeOpen && ($live.denied || ($route.viewId !== null && !showsReadings($live, $route.viewId)))) {
      return paneText(paneKind($live), $route.label)[0]
    }
    if ($route.kind === 'home' && $homeView.viewId === 'home' && $view.viewId !== 'home') {
      return bannerText($live)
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
    preventDefault: () => void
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

  // Escape closes the top layer only: the picker, then a detail, then Arrange or the room.
  // A held key repeats, and a repeat closes nothing more.
  function onkeydown(event: Press): void {
    if (event.key !== 'Escape' || event.repeat || event.defaultPrevented) return
    event.preventDefault()
    dismiss()
  }

  // Return focus to the room opener after the popup unmounts.
  let previousRoom: string | null = null
  $effect(() => {
    const current = $route
    const previous = previousRoom
    previousRoom = current.slug
    if (previous && current.kind === 'home') {
      void tick().then(() => {
        // Preserve focus when Home itself was selected in the header.
        if (document.activeElement === document.body) {
          document.querySelector<globalThis.HTMLElement>(`[data-testid="nav-${previous}"]`)?.focus({ preventScroll: true })
        }
      })
    }
  })

  // Lazy popup actions own motion. A fallback still closes a loading/failed popup.
  function dismissSheet(): boolean {
    const nodes = document.querySelectorAll('[data-sheet]')
    const top = nodes[nodes.length - 1]
    return !!top && !top.dispatchEvent(new globalThis.Event('sheet-dismiss', { cancelable: true }))
  }

  function dismiss(): void {
    if ($themeOpen) shutTheme()
    else if ($detail) { if (!dismissSheet()) detail.set(null) }
    else if ($editingRoom) editingRoom.set(false)
    else if ($arrange.on) toggleArrange()
    else if ($route.kind === 'room') {
      if (dismissSheet()) return
      document.querySelector<globalThis.HTMLElement>('.rail [aria-current]')?.focus({ preventScroll: true })
      goHome()
    }
  }
</script>

<svelte:window {onkeydown} />

<div class="frame">
  <header class="line" inert={popup}>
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
    {#if $route.kind !== 'diagnostics'}
      <div class="home-layer" inert={$route.kind === 'room'} aria-hidden={$route.kind === 'room' ? 'true' : undefined}>
        <ModuleSlot slotId="home" label="Home" load={ROUTE_MODULES.home} />
      </div>
    {/if}
    {#if $route.kind === 'room' || $detail}
      <button type="button" class="scrim" class:under-sheet={$route.kind === 'room' && !!$detail} inert={cctv} tabindex="-1" aria-label="Dismiss" onclick={dismiss}></button>
    {/if}
    {#if $route.kind !== 'home'}
      {#key $route.id}
        <ModuleSlot slotId={$route.id} label={$route.label} load={ROUTE_MODULES[$route.kind]} />
      {/key}
    {/if}
    {#if $themeOpen}
      {#if Theme}
        <Theme onclose={shutTheme} />
      {:else}
        <section id="theme" class="detail theme" role="status">
          <button type="button" class="chip" onclick={shutTheme}>Back</button>
          {themeFailed ? 'Theme unavailable. Close and try again.' : 'Loading themes…'}
        </section>
      {/if}
    {/if}
  </main>

  <nav inert={popup} class="rail" aria-label="Rooms" data-testid="rail">
    {#each ROOMS as [slug, label] (slug)}
      <a
        href={hrefFor(`rooms/${slug}`)}
        data-testid="nav-{slug}"
        aria-current={$route.slug === slug ? 'page' : undefined}
      >
        <span><Icon name={slug} /></span>
        <span class="room-label">{slug === 'bed-bath-beyond' ? 'Bed & Bath' : slug === 'driveway-garage' ? 'Drive & Garage' : label}</span>
      </a>
    {/each}
  </nav>
  {#if $assistant}
    {@const { View, url } = $assistant}
    <View {url} />
  {/if}
</div>
