<script lang="ts">
  import { onMount, tick, type Snippet } from 'svelte'
  import { sheet } from './sheet.ts'
  import type { DeviceControls } from '../core/device-controls.ts'
  import PhotoGlance from './PhotoGlance.svelte'
  import BoardFrame from './BoardFrame.svelte'
  import FactCard from './FactCard.svelte'
  import { useTimerBoard } from '../core/timer-view.ts'
  import Icon from '../shell/Icon.svelte'
  import { cameraDemand, cameraEntries } from '../core/camera-demand.ts'
  import { detail, route, session, now, themeOpen, view } from '../shell/runtime.ts'
  import { bannerText } from '../core/status.ts'
  import { boardNote, healthReadings, type Entry } from '../core/view-model.ts'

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
      photoAsking = 'grants' in $live && Array.isArray($live.grants) && $live.grants.length > 0
      // An answer that hangs must not keep the photo away.
      setTimeout(() => { photoAsking = false }, 3000)
      void import('./PhotoSettings.svelte').then(module => PhotoSettings = module.default, () => photoAsking = false)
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
    ['light', 'fan', 'cover', 'switch', 'lock', 'climate', 'scene', 'media_player', 'sensor', 'binary_sensor'].includes(entries[0].kind))

  // Both views stay reachable when the other one occupies the shared Home slot.
  const alternate = $derived($detail?.group === 'timers' ? { group: 'countdown', title: 'Countdown' }
    : $detail?.group === 'countdown' ? { group: 'timers', title: 'Timers' } : null)
  const homeGroup = $derived($view.viewId === 'home' && !$detail?.key ? $detail?.group : undefined)
  const board = $derived(homeGroup === 'board' ? entries.find(entry => entry.boardFrame || entry.hasBoardStatus) ?? entries[0] : undefined)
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
  // A display with controls waits for the editor's answer, so the sheet does not change its layout once it is open.
  let photoAsking = $state.raw(false)
  const photoLive = $derived(homeGroup === 'photos' && !!epoch && epoch === $live.epoch && $live.available && !$live.stale && !$live.denied && $live.phase === 'live')
  let PhotoSettings = $state.raw<typeof import('./PhotoSettings.svelte').default>()
  let movieFailed = $state.raw(false)
  let MovieDetail = $state.raw<typeof import('./MovieDetail.svelte').default>()
  const title = $derived(homeGroup === 'movies' ? 'Media & Movies'
    : homeGroup === 'calendar' ? 'Family Calendar' : $detail?.title)
</script>

<div class="detail" class:cinema={homeGroup === 'movies'} class:cctv class:compact={instrument} bind:this={sheetNode} role="dialog" aria-modal={cctv ? 'true' : undefined} aria-label={title} data-testid="detail" data-entry={$detail?.key ? entries[0]?.kind : undefined}>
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
      <h1 class="grow ell">{title}</h1>
      {#if instrument}<span class="muted ell">{$route.label}</span>{/if}
      {#if alternate && $view.byGroup[alternate.group]?.length}
        <button type="button" class="chip" data-testid="switch-time" onclick={() => detail.set(alternate)}>{alternate.title}</button>
      {/if}
      {#if !$detail?.key && !['movies', 'photos', 'notifications', 'countdown', 'timers', 'health', 'board', 'calendar', 'garage', 'locks', 'weather', 'music'].includes(homeGroup ?? '')}<span class="muted">{entries.length === 1 ? '1 item' : `${entries.length} items`}</span>{/if}
    </div>
  {/if}
  {#if PhotoSettings && photoLive && epoch}
    <PhotoSettings {entries} {epoch} visible={photoEditorVisible} show={value => { photoEditorVisible = value; photoAsking = false }} />
  {/if}
  {#if device && instrument}
    <div class="device-sheet" data-testid="detail-{entries[0].key}">
      {@render device(entries[0])}
    </div>
  {:else if NowPlaying && entries.length === 1 && entries[0].kind === 'media_player' && ($detail?.key || $detail?.group === 'music')}
    <NowPlaying entry={entries[0]} />
  {:else if homeGroup === 'calendar' && CalendarAgenda}
    <CalendarAgenda {entries} now={$now} weather={$view.byGroup.weather} />
  {:else if BoardDetail && board && !$detail?.boardInfo}
    <BoardDetail frame={board.boardFrame} note={boardNote(board)} now={$now} raw={$live.model?.[board.key]} offline={!!bannerText($live)}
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
  {:else if homeGroup === 'weather' && WeatherDetail && entries.length}
    <WeatherDetail {entries} now={$now} />
  {:else if homeGroup === 'notifications' && NoticeDetail}
    <NoticeDetail {entries} now={$now} />
  {:else if homeGroup === 'health' && HealthDetail}
    <HealthDetail {entries} now={$now} />
  {:else if (homeGroup === 'lunch' || homeGroup === 'schedule') && SchoolDetail}
    <SchoolDetail {entries} now={$now} />
  {:else if photoAsking && photoLive}
    <p class="muted wait" role="status">Opening photos…</p>
  {:else if !photoEditorVisible}
    <div class="sheets" class:single={entries.length < 2}>
      {#each entries as entry (entry.key)}
        <FactCard {entry} now={$now} />
        {#if entry.boardFrame}
          <article class="card"><BoardFrame frame={entry.boardFrame} /></article>
        {/if}
        {#if entry.photoRevision}
          <article class="card portrait"><PhotoGlance {entry} /></article>
        {/if}
      {:else}
        <p class="card muted">This is no longer reported.</p>
      {/each}
    </div>
  {/if}
</div>

<style>
  /* Shared by every card detail and room sheet. Home never matches these, so they load here. */
  :global {
    .agenda-days,
    .banks,
    .sheets {
      display: grid;
      flex: 1;
      grid-template-columns: repeat(4, minmax(0, 1fr));
      gap: var(--gap);
      align-content: start;
      align-items: start;
      min-height: 0;
      overflow-y: auto;
      touch-action: pan-y;
    }

    .sheets {
      grid-template-columns: repeat(3, minmax(0, 1fr));
    }

    .sheets.single {
      grid-template-columns: minmax(0, 920px);
    }

    .empty {
      grid-column: 1 / -1;
    }

    .fact {
      display: flex;
      flex-direction: column;
      gap: 8px;
      overflow-wrap: anywhere;
    }

    .fact .facts {
      margin-top: 8px;
      padding-top: 12px;
      border-top: 1px solid var(--line);
    }

    .fact .facts:empty {
      display: none;
    }

    /* A neutral background lets the poster art carry the color. Keep one close
       button and a central grabber without using extra height for the grabber. */
    .frame main .home > .detail.cinema:not(.cctv) {
      --ink: light-dark(#1e2333, #eef1fa);
      --muted: light-dark(#545c6c, #b6bdce);
      --surface: light-dark(#fff, #282a32);
      --high: light-dark(#dce3ed, #383c47);
      --line: light-dark(#c2c8d1, #ffffff24);
      --primary: light-dark(#175997, #75baff);
      --on-primary: light-dark(#fff, #07192c);
      --sheet-pad: clamp(12px, 1.2vw, 20px);
      padding-top: 6px;
      padding-bottom: max(6px, env(safe-area-inset-bottom));
      background: light-dark(#f0f3f8, #1c1d21);
      color: var(--ink);
      border-radius: 16px 16px 0 0;
      gap: 4px;
    }

    .detail.cinema > .sheet-handle { position: absolute; top: 0; z-index: 1; }

    .detail.cinema > .line {
      --tap: 48px;
      border-bottom: 1px solid var(--line);
      padding-bottom: 6px;
    }

    .home .detail.cinema > .line h1 {
      font: 700 clamp(13px, 1.4vh, 16px)/1.3 var(--font);
      letter-spacing: .12em;
      text-transform: uppercase;
    }

    /* Center single readings and short access lists. Keep longer lists scrollable. */
    .room > .detail:has(> .sheets.single),
    .home > .detail:has(> .access-sheets) {
      height: fit-content;
      max-height: calc(100% - 96px);
      margin: auto;
    }

    .room > .detail:has(> .sheets.single) { width: min(760px, 100% - 12vw); }

    .room .sheets.single,
    .home > .detail > .access-sheets { flex: 0 1 auto; }

    .home > .detail:has(> .access-sheets.single) { max-width: 760px; }

    .home > .detail:has(> .access-sheets[data-group='garage']) { max-width: 75vw; }

    .room .detail:has(> .sheets.single) h1 { font-size: clamp(20px, 1.5vw, 24px); }

    /* Direct entries already have a title above and a named percentage in Facts. */
    .room .detail[data-entry] .fact > h2,
    .room .detail:is([data-entry='light'], [data-entry='fan'], [data-entry='cover']) .fact > p.muted:has(+ .facts:not(:empty)) {
      display: none;
    }

    /* One device: a centred card as tall as its controls, over the room it belongs to. */
    .frame main .room > .detail.compact:not(.cctv) {
      inset: 0;
      width: min(720px, 100% - 2 * var(--inset));
      height: fit-content;
      max-height: calc(100% - 2 * var(--sheet-edge));
      margin: auto;
      border-radius: calc(var(--card) + 4px);
    }

    .compact > .line > .muted { max-width: 34%; }

    .frame main .room > .detail > .sheets.single,
    .frame main .home > .detail > .access-sheets { flex: 1; }

    .device-sheet { overflow-y: auto; min-height: 0; }

    .sheet-handle {
      display: flex;
      flex: none;
      align-self: center;
      align-items: center;
      justify-content: center;
      width: 96px;
      height: 28px;
      min-height: 28px;
      padding: 0;
      border: 0;
      background: transparent;
      touch-action: none;
      cursor: grab;
    }

    .sheet-handle > span { width: 44px; height: 5px; border-radius: 8px; background: var(--muted); opacity: .65; }

    .sheet-handle:active:enabled { transform: none; cursor: grabbing; }

    /* Only the moving sheet gets a snapshot. Home (or the room underneath a
       detail) stays in place. The group preserves the captured screen coordinates,
       including a partial drag. Move its old pixels down without a cross-fade. */
    .sheet-enter { animation: sheet-up .19s cubic-bezier(.2,.8,.25,1); }

    .sheet-settle { transition: transform .14s ease-out; }

    .sheet-exit { position: fixed; inset: 0; z-index: 20; touch-action: none; }

    :root:has(> body > .sheet-exit) { view-transition-name: none; }

    :root:has(> body > .sheet-exit)::view-transition { pointer-events: none; }

    ::view-transition-old(sheet) { animation: sheet-down .16s cubic-bezier(.3,.2,.65,1) both; }

    ::view-transition-old(scrim) { animation-duration: .16s; }

    @keyframes sheet-up { from { transform: translateY(100%); } to { transform: translateY(0); } }

    @keyframes sheet-down { from { transform: translateY(0); } to { transform: translateY(100%); } }

    @media (prefers-reduced-motion: reduce) {
      .sheet-enter { animation: none; }
      ::view-transition-old(sheet) { animation: none; }
      .sheet-settle { transition: none; }
    }

    /* CCTV owns the full viewport, including Home and the room dock. */
    .frame main .home > .detail.cctv {
      position: fixed;
      top: 0;
      right: 0;
      bottom: 0;
      left: 0;
      display: flex;
      flex-direction: column;
      height: auto;
      width: auto;
      z-index: 8;
      margin: 0;
      border: 0;
      border-radius: 0;
      padding: 0;
      gap: 0;
      background: #000;
      color: #fff;
      box-shadow: none;
      overflow: hidden;
    }

    .cctv > p { margin: auto; font: 400 16px/1.3 var(--font); }

    .cctv > .exit-cctv {
      position: absolute;
      z-index: 4;
      top: 8px;
      right: 8px;
      width: 48px;
      height: 48px;
      display: grid;
      place-items: center;
      padding: 0;
      color: #fff;
      background: #000a;
      border-radius: 4px;
    }

    .exit-cctv svg { width: 23px; height: 23px; }
  }
</style>
