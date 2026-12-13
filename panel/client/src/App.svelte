<script lang="ts">
  import { EVERYDAY_LAYOUT } from './core/layout.ts'
  import { ROOMS, hrefFor } from './core/router.ts'
  import { bannerText } from './core/status.ts'
  import Icon from './shell/Icon.svelte'
  import ModuleSlot from './shell/ModuleSlot.svelte'
  import { ROUTE_MODULES } from './shell/registry.ts'
  import { arrange, now, resetLayout, route, session, toggleArrange, undoArrange, version, view } from './shell/runtime.ts'

  const live = session.state
  const versionState = version.state

  const clockFormat = new Intl.DateTimeFormat(undefined, { hour: 'numeric', minute: '2-digit' })
  const dateFormat = new Intl.DateTimeFormat(undefined, { weekday: 'long', month: 'long', day: 'numeric' })

  // The notice is for values that are on screen. A view with nothing to show says why itself.
  const shown = $derived($route.viewId !== null && $view.viewId === $route.viewId && $live.model !== null)
  const banner = $derived(shown ? bannerText($live) : null)
  const pickedLabel = $derived(EVERYDAY_LAYOUT.slots.find((slot) => slot.id === $arrange.picked)?.label)
</script>

<div class="frame">
  <header class="line">
    <div class="row">
      <span class="clock" data-testid="clock">{clockFormat.format($now)}</span>
      <span class="date muted" data-testid="date">{dateFormat.format($now)}</span>
    </div>
    {#if $arrange.on}
      <div class="banner tint grow" role="status" data-testid="arrange-bar">
        <span class="grow ell">
          {pickedLabel ? `Now tap the card ${pickedLabel} should swap with.` : 'Tap a card, then the card to swap it with.'}
        </span>
        <button type="button" class="chip" data-testid="arrange-undo" disabled={$arrange.undo.length === 0} onclick={undoArrange}>
          <Icon name="undo" />Undo
        </button>
        <button type="button" class="chip" data-testid="arrange-reset" onclick={resetLayout}>Reset</button>
      </div>
    {:else if banner}
      <div class="banner warn grow" role="status" data-testid="stale-banner"><Icon name="alert" />{banner}</div>
    {:else}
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
