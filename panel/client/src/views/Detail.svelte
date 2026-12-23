<script lang="ts">
  import { onMount, tick, type Snippet } from 'svelte'
  import { sheet } from './sheet.ts'
  import type { DeviceControls } from '../core/device-controls.ts'
  import Photo from './Photo.svelte'
  import BoardFrame from './BoardFrame.svelte'
  import FactCard from './FactCard.svelte'
  import { useTimerBoard } from '../core/timer-view.ts'
  import Icon from '../shell/Icon.svelte'
  import { cameraDemand, cameraEntries } from '../core/camera-demand.ts'
  import { detail, route, session, now, themeOpen, view } from '../shell/runtime.ts'
  import { bannerText } from '../core/status.ts'
  import { healthReadings, type Entry } from '../core/view-model.ts'

  let sheetNode = $state.raw<globalThis.HTMLElement>()
  let behavior: ReturnType<typeof sheet> | undefined
  onMount(() => {
    if (!sheetNode) return
    behavior = sheet(sheetNode, { close: () => detail.set(null), enabled: !cctv, state: session.state })
    return () => behavior?.destroy()
  })
  $effect(() => {
    const enabled = !cctv
    behavior?.update({ close: () => detail.set(null), enabled, state: session.state })
  })

  // Only Room supplies the device instrument.
  let { device, controls }: { device?: Snippet<[Entry]>; controls?: DeviceControls } = $props()
  // The opener remains mounted behind the sheet, even in a scrolled room.
  const opener = $route.kind === 'room' ? document.activeElement as globalThis.HTMLElement : null
  onMount(() => {
    if (homeGroup === 'calendar') {
      void import('./CalendarAgenda.svelte').then(module => CalendarAgenda = module.default, () => {})
    }
    if (homeGroup === 'notifications') {
      void import('./NoticeDetail.svelte').then(module => NoticeDetail = module.default, () => {})
    }
    // The header switches between these two without remounting this sheet.
    if (homeGroup === 'timers' || homeGroup === 'countdown') {
      void import('./TimerDetail.svelte').then(module => TimerDetail = module.default, () => {})
      void import('./CountdownDetail.svelte').then(module => CountdownDetail = module.default, () => {})
    }
    if (homeGroup === 'board') {
      void import('./BoardDetail.svelte').then(module => BoardDetail = module.default, () => {})
    }
    if (homeGroup === 'weather') {
      void import('./WeatherDetail.svelte').then(module => WeatherDetail = module.default, () => {})
    }
    if (homeGroup === 'health') {
      void import('./HealthDetail.svelte').then(module => HealthDetail = module.default, () => {})
    }
    if (homeGroup === 'climate') {
      void import('./ClimateDetail.svelte').then(module => ClimateDetail = module.default, () => {})
    }
    if (homeGroup === 'music' || entries[0]?.kind === 'media_player') {
      void import('./NowPlaying.svelte').then(module => NowPlaying = module.default, () => {})
    }
    if (homeGroup === 'garage' || homeGroup === 'locks') {
      void import('./AccessDetail.svelte').then(module => AccessDetail = module.default, () => {})
    }
    if (homeGroup === 'cameras') {
      void import('./CameraDetail.svelte').then(module => CameraDetail = module.default, () => cameraFailed = true)
    }
    if (homeGroup === 'lunch' || homeGroup === 'schedule') {
      void import('./SchoolDetail.svelte').then(module => SchoolDetail = module.default, () => {})
    }
    if (homeGroup === 'photos' && import.meta.env.VITE_PANEL_CONTROLS === '1') {
      void import('./PhotoSettings.svelte').then(module => PhotoSettings = module.default, () => {})
    }
    if (homeGroup === 'movies') {
      void import('./MovieDetail.svelte').then(module => MovieDetail = module.default, () => movieFailed = true)
    }
    if (!$themeOpen) document.getElementById('detail-back')?.focus()
    if (!opener) return
    return () => void tick().then(() => {
      if (opener?.isConnected && !opener.closest('[inert]')) opener.focus({ preventScroll: true })
    })
  })

  // The sheet reads the live view, so it keeps up with diffs while it is open.
  const live = session.state
  const entries = $derived.by(() => {
    const target = $detail
    if (!target) return []
    if (target.keys) {
      const available = new Map($view.entries.map(entry => [entry.key, entry]))
      return target.keys.flatMap(key => available.get(key) ?? [])
    }
    if (target.key) return $view.entries.filter((entry) => entry.key === target.key)
    const rows = $view.byGroup[target.group ?? ''] ?? []
    return target.group === 'health' ? healthReadings(rows, $now, !!bannerText($live)) : rows
  })
  const instrument = $derived(device && $detail?.key && entries.length === 1 &&
    (entries[0].roomOrder || controls?.has(entries[0])) &&
    ['light', 'fan', 'cover', 'switch', 'lock', 'climate', 'scene'].includes(entries[0].kind))

  // Both views stay reachable when the other one occupies the shared Home slot.
  const alternate = $derived($detail?.group === 'timers' ? { group: 'countdown', title: 'Countdown' }
    : $detail?.group === 'countdown' ? { group: 'timers', title: 'Timers' } : null)
  const homeGroup = $derived($view.viewId === 'home' && !$detail?.key ? $detail?.group : undefined)
  const board = $derived(homeGroup === 'board' ? entries.find(entry => entry.boardFrame || entry.hasBoardStatus) : undefined)
  // Generic readings remain visible when a binding supplies status but no media source.
  const cameras = $derived(homeGroup === 'cameras' ? cameraEntries(entries) : [])
  const cctv = $derived(homeGroup === 'cameras' && cameras.length > 0)
  // Bind to the opening epoch, even if a new snapshot arrives during import.
  const epoch = $live.epoch
  // While a detail loads or if its chunk fails, keep the normal, live text cards.
  let CalendarAgenda = $state.raw<typeof import('./CalendarAgenda.svelte').default>()
  let NoticeDetail = $state.raw<typeof import('./NoticeDetail.svelte').default>()
  let TimerDetail = $state.raw<typeof import('./TimerDetail.svelte').default>()
  let CountdownDetail = $state.raw<typeof import('./CountdownDetail.svelte').default>()
  let HealthDetail = $state.raw<typeof import('./HealthDetail.svelte').default>()
  let BoardDetail = $state.raw<typeof import('./BoardDetail.svelte').default>()
  let WeatherDetail = $state.raw<typeof import('./WeatherDetail.svelte').default>()
  let cameraFailed = $state.raw(false)
  let ClimateDetail = $state.raw<typeof import('./ClimateDetail.svelte').default>()
  let NowPlaying = $state.raw<typeof import('./NowPlaying.svelte').default>()
  let AccessDetail = $state.raw<typeof import('./AccessDetail.svelte').default>()
  let CameraDetail = $state.raw<typeof import('./CameraDetail.svelte').default>()
  let SchoolDetail = $state.raw<typeof import('./SchoolDetail.svelte').default>()
  let photoEditorVisible = $state.raw(false)
  let PhotoSettings = $state.raw<typeof import('./PhotoSettings.svelte').default>()
  let movieFailed = $state.raw(false)
  let MovieDetail = $state.raw<typeof import('./MovieDetail.svelte').default>()
  const title = $derived(homeGroup === 'movies' ? 'Media & Movies'
    : homeGroup === 'calendar' ? 'Family Calendar' : $detail?.title)
</script>

<div class="detail" class:cinema={homeGroup === 'movies'} class:cctv bind:this={sheetNode} role="dialog" aria-modal={cctv ? 'true' : undefined} aria-label={title} data-testid="detail" data-entry={$detail?.key ? entries[0]?.kind : undefined}>
  {#if cctv}
    <button type="button" class="exit-cctv" id="detail-back" aria-label="Back to Home" data-testid="back" onclick={() => detail.set(null)}>
      <Icon name="home" />
    </button>
  {:else}
    <button type="button" class="sheet-handle" data-sheet-handle data-sheet-close aria-label="Dismiss details"><span></span></button>
    <div class="line">
      <button type="button" class="chip close" id="detail-back" data-testid="back" data-sheet-close>
        <Icon name="close" />Close
      </button>
      {#if instrument}<h1 class="grow ell">{$route.label}</h1>{:else}<h1 class="grow ell">{title}</h1>{/if}
      {#if alternate && $view.byGroup[alternate.group]?.length}
        <button type="button" class="chip" data-testid="switch-time" onclick={() => detail.set(alternate)}>{alternate.title}</button>
      {/if}
      {#if !$detail?.key && !['movies', 'photos', 'notifications', 'countdown', 'health', 'board', 'calendar', 'garage', 'locks'].includes(homeGroup ?? '')}<span class="muted">{entries.length === 1 ? '1 item' : `${entries.length} items`}</span>{/if}
    </div>
  {/if}
  {#if PhotoSettings && homeGroup === 'photos' && epoch && epoch === $live.epoch && $live.available && !$live.stale && !$live.denied && $live.phase === 'live'}
    <PhotoSettings {entries} {epoch} visible={photoEditorVisible} show={value => photoEditorVisible = value} />
  {/if}
  {#if NowPlaying && entries.length === 1 && entries[0].kind === 'media_player' && ($detail?.key || $detail?.group === 'music')}
    <NowPlaying entry={entries[0]} />
  {:else if device && instrument}
    <div class="device-sheet" data-testid="detail-{entries[0].key}">
      {@render device(entries[0])}
    </div>
  {:else if homeGroup === 'calendar' && CalendarAgenda}
    <CalendarAgenda {entries} now={$now} weather={$view.byGroup.weather} />
  {:else if BoardDetail && board && !$detail?.boardInfo}
    <BoardDetail frame={board.boardFrame} now={$now} raw={$live.model?.[board.key]} offline={!!bannerText($live)}
      more={() => $detail && detail.set({ ...$detail, boardInfo: true })} />
  {:else if homeGroup === 'movies' && MovieDetail}
    <MovieDetail {entries} now={$now} initial={$detail?.movie} />
  {:else if homeGroup === 'movies' && !movieFailed}
    <p class="muted" role="status">Loading titles…</p>
  {:else if (homeGroup === 'garage' || homeGroup === 'locks') && AccessDetail}
    <AccessDetail {entries} now={$now} group={homeGroup} {epoch} />
  {:else if cctv}
    {#if CameraDetail}
      <CameraDetail entries={cameras} {epoch} demand={cameraDemand(cameras, $live, epoch, !$themeOpen)} />
    {:else}
      <p role="status">{cameraFailed ? 'Cameras unavailable' : 'Opening cameras…'}</p>
    {/if}
  {:else if homeGroup === 'climate' && ClimateDetail}
    <ClimateDetail {entries} now={$now} stale={!!bannerText($live)} />
  {:else if homeGroup === 'countdown' && CountdownDetail}
    <CountdownDetail {entries} now={$now} />
  {:else if homeGroup === 'timers' && TimerDetail && useTimerBoard(entries)}
    <TimerDetail {entries} now={$now} />
  {:else if homeGroup === 'weather' && WeatherDetail && entries.some((entry) => entry.forecast?.length)}
    <WeatherDetail {entries} now={$now} />
  {:else if homeGroup === 'notifications' && NoticeDetail}
    <NoticeDetail {entries} now={$now} />
  {:else if homeGroup === 'health' && HealthDetail}
    <HealthDetail {entries} now={$now} />
  {:else if (homeGroup === 'lunch' || homeGroup === 'schedule') && SchoolDetail}
    <SchoolDetail {entries} now={$now} />
  {:else if !photoEditorVisible}
    <div class="sheets" class:single={entries.length < 2}>
      {#each entries as entry (entry.key)}
        <FactCard {entry} now={$now} />
        {#if entry.boardFrame}
          <article class="card"><BoardFrame frame={entry.boardFrame} /></article>
        {/if}
        {#if entry.photoRevision}
          <article class="card portrait"><span class="photo-frame"><Photo revision={entry.photoRevision} album={entry.photoFilter} /></span></article>
        {/if}
      {:else}
        <p class="card muted">This is no longer reported.</p>
      {/each}
    </div>
  {/if}
</div>
