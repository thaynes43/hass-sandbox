<script lang="ts">
  import { ROUTES, hrefFor } from './core/router.ts'
  import ModuleSlot from './shell/ModuleSlot.svelte'
  import { ROUTE_MODULES } from './shell/registry.ts'
  import { route, session, version } from './shell/runtime.ts'

  const live = session.state
  const versionState = version.state

  const FEEDBACK = {
    rejected: 'That was not allowed.',
    error: 'That did not work.',
    // The command may have reached the device, so these never claim nothing changed.
    timeout: 'Change not confirmed.',
    disconnected: 'Connection lost. Change not confirmed.',
    unavailable: 'Home Assistant is unavailable. Change not confirmed.',
  }

  const status = $derived(
    $live.phase === 'live' && $live.available && !$live.stale
      ? null
      : $live.stale
        ? 'Reconnecting. Values may be out of date.'
        : $live.phase === 'live'
          ? 'Home Assistant is unavailable.'
          : 'Connecting.',
  )

  const clockFormat = new Intl.DateTimeFormat(undefined, { hour: 'numeric', minute: '2-digit' })
  const readClock = () => clockFormat.format(new Date())
  let clock = $state(readClock())

  // One wake-up per minute, aligned to the minute. Nothing ticks faster while idle.
  $effect(() => {
    let timer: ReturnType<typeof setTimeout>
    const tick = () => {
      clock = readClock()
      timer = setTimeout(tick, 60_000 - (Date.now() % 60_000) + 50)
    }
    tick()
    return () => clearTimeout(timer)
  })
</script>

<div class="frame">
  <header class="line">
    <span class="clock">{clock}</span>
    {#if status}
      <div class="banner warn grow" role="status" data-testid="stale-banner">{status}</div>
    {/if}
    {#if $live.feedback}
      <div class="banner fail grow" role="alert" data-testid="feedback">{FEEDBACK[$live.feedback.reason]}</div>
    {/if}
    {#if !status && !$live.feedback}
      <span class="grow"></span>
    {/if}
    {#if $versionState.updateAvailable}
      <span class="chip">Update ready</span>
    {/if}
  </header>

  <main>
    {#key $route.id}
      <ModuleSlot slotId={$route.id} label={$route.label} load={ROUTE_MODULES[$route.kind]} />
    {/key}
  </main>

  <nav class="rail" aria-label="Panel">
    {#each ROUTES.filter((item) => item.nav) as item (item.id)}
      <a
        class="label"
        href={hrefFor(item.id)}
        aria-current={$route.id === item.id || ($route.kind === 'room' && item.kind === 'rooms') ? 'page' : undefined}
      >
        {item.label}
      </a>
    {/each}
  </nav>
</div>
