<script lang="ts">
  import { EVERYDAY_LAYOUT } from './core/layout.ts'
  import { ROOMS, hrefFor } from './core/router.ts'
  import { staleNotice } from './core/status.ts'
  import { clockFace } from './core/view-model.ts'
  import Icon from './shell/Icon.svelte'
  import ModuleSlot from './shell/ModuleSlot.svelte'
  import { ROUTE_MODULES } from './shell/registry.ts'
  import { arrange, now, resetLayout, route, session, toggleArrange, undoArrange, version, view } from './shell/runtime.ts'

  const live = session.state
  const versionState = version.state

  const dateFormat = new Intl.DateTimeFormat(undefined, { weekday: 'long', month: 'long', day: 'numeric' })

  // The notice is for values that are on screen. A view with nothing to show says why itself.
  // It does not depend on Arrange: readings that may be old say so in every mode.
  const banner = $derived($view.viewId === $route.viewId ? staleNotice($live, $route.viewId) : null)
  const pickedLabel = $derived(EVERYDAY_LAYOUT.slots.find((slot) => slot.id === $arrange.picked)?.label)
  // Next to the notice the Arrange bar has less width, so it says the same in fewer words.
  const hint = $derived(
    banner
      ? pickedLabel
        ? `Tap the card to swap with ${pickedLabel}.`
        : 'Tap two cards to swap them.'
      : pickedLabel
        ? `Now tap the card ${pickedLabel} should swap with.`
        : 'Tap a card, then the card to swap it with.',
  )
</script>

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
      {#if $route.kind === 'home'}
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
      <a class="chip" href={hrefFor('home')} data-testid="nav-home" aria-current={$route.kind === 'home' ? 'page' : undefined}>
        <Icon name="home" />Home
      </a>
      <a
        class="chip icon"
        href={hrefFor('diagnostics')}
        data-testid="nav-diagnostics"
        aria-label="Diagnostics"
        aria-current={$route.kind === 'diagnostics' ? 'page' : undefined}
      >
        <Icon name="panel" />
      </a>
    </div>
  </header>

  <main>
    {#key $route.id}
      <ModuleSlot slotId={$route.id} label={$route.label} load={ROUTE_MODULES[$route.kind]} />
    {/key}
  </main>

  <nav class="rail" aria-label="Rooms" data-testid="rail">
    {#each ROOMS as [slug, label] (slug)}
      <a href={hrefFor(`rooms/${slug}`)} data-testid="nav-{slug}" aria-current={$route.slug === slug ? 'page' : undefined}>
        <span><Icon name={slug} /></span>
        {label}
      </a>
    {/each}
  </nav>
</div>
