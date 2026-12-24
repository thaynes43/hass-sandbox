<script lang="ts">
  import { onMount, tick, type Snippet } from 'svelte'
  import { sheet } from './sheet.ts'
  import type { DeviceControls } from '../core/device-controls.ts'
  import PhotoGlance from './PhotoGlance.svelte'
  import BoardFrame from './BoardFrame.svelte'
  import FactCard from './FactCard.svelte'
  import History from './History.svelte'
  import { useTimerBoard } from '../core/timer-view.ts'
  import Icon from '../shell/Icon.svelte'
  import Lost from '../shell/Lost.svelte'
  import { cameraDemand, cameraEntries } from '../core/camera-demand.ts'
  import { detail, noteFault, notice, route, session, now, themeOpen, view } from '../shell/runtime.ts'
  import { boardFact } from '../core/board-detail.ts'
  import { bannerText } from '../core/status.ts'
  import { boardNote, healthReadings, type Entry } from '../core/view-model.ts'

  let sheetNode = $state.raw<globalThis.HTMLElement>()
  let behavior: ReturnType<typeof sheet> | undefined
  onMount(() => {
    if (!sheetNode) return
    behavior = sheet(sheetNode, { close: () => detail.set(null), enabled: !cctv })
    return () => behavior?.destroy()
  })
  $effect(() => {
    const enabled = !cctv
    behavior?.update({ close: () => detail.set(null), enabled })
  })

  // Only Room supplies the device instrument.
  let { device, controls }: { device?: Snippet<[Entry]>; controls?: DeviceControls } = $props()
  // The opener remains mounted behind the sheet, even in a scrolled room.
  const opener = $route.kind === 'room' ? document.activeElement as globalThis.HTMLElement : null
  onMount(() => {
    setTimeout(() => { coming = false }, 1000)
    const late = own ? setTimeout(lose, 10_000) : undefined
    let due = 1
    // After a fault there is no view.
    const came = (view: unknown) => {
      if (!view || (due -= 1)) return
      clearTimeout(late)
      lost = false
    }
    if (homeGroup === 'calendar') {
      void import('./CalendarAgenda.svelte').then(module => CalendarAgenda = module.default, lose).then(came)
    }
    if (homeGroup === 'notifications') {
      void import('./NoticeDetail.svelte').then(module => NoticeDetail = module.default, lose).then(came)
    }
    // The header switches between these two without remounting this sheet.
    if (homeGroup === 'timers' || homeGroup === 'countdown') {
      due = 2
      void import('./TimerDetail.svelte').then(module => TimerDetail = module.default, lose).then(came)
      void import('./CountdownDetail.svelte').then(module => CountdownDetail = module.default, lose).then(came)
    }
    if (homeGroup === 'board') {
      void import('./BoardDetail.svelte').then(module => BoardDetail = module.default, lose).then(came)
    }
    if (homeGroup === 'weather') {
      void import('./WeatherDetail.svelte').then(module => WeatherDetail = module.default, lose).then(came)
    }
    if (homeGroup === 'health') {
      void import('./HealthDetail.svelte').then(module => HealthDetail = module.default, lose).then(came)
    }
    if (homeGroup === 'climate') {
      void import('./ClimateDetail.svelte').then(module => ClimateDetail = module.default, lose).then(came)
    }
    if (homeGroup === 'music' || entries[0]?.kind === 'media_player') {
      void import('./NowPlaying.svelte').then(module => NowPlaying = module.default, lose).then(came)
    }
    if (homeGroup === 'garage' || homeGroup === 'locks') {
      void import('./AccessDetail.svelte').then(module => AccessDetail = module.default, lose).then(came)
    }
    if (homeGroup === 'cameras') {
      void import('./CameraDetail.svelte').then(module => CameraDetail = module.default, lose).then(came)
    }
    if (homeGroup === 'lunch' || homeGroup === 'schedule') {
      void import('./SchoolDetail.svelte').then(module => SchoolDetail = module.default, lose).then(came)
    }
    if (homeGroup === 'photos' && import.meta.env.VITE_PANEL_CONTROLS === '1') {
      photoAsking = 'grants' in $live && Array.isArray($live.grants) && $live.grants.length > 0
      // An answer that hangs must not keep the photo away.
      setTimeout(() => { photoAsking = false }, 3000)
      void import('./PhotoSettings.svelte').then(module => PhotoSettings = module.default, () => photoAsking = false)
    }
    if (homeGroup === 'movies') {
      void import('./MovieDetail.svelte').then(module => MovieDetail = module.default, lose).then(came)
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
    return target.group === 'health' ? healthReadings(rows, $now, !!bannerText($live))
      : target.boardInfo ? rows.map(boardFact) : rows
  })
  const instrument = $derived(device && $detail?.key && entries.length === 1 &&
    (entries[0].roomOrder || controls?.has(entries[0])) &&
    ['light', 'fan', 'cover', 'switch', 'lock', 'climate', 'scene', 'media_player', 'sensor', 'binary_sensor'].includes(entries[0].kind))

  // Both views stay reachable when the other one occupies the shared Home slot.
  const alternate = $derived($detail?.group === 'timers' ? { group: 'countdown', title: 'Countdown' }
    : $detail?.group === 'countdown' ? { group: 'timers', title: 'Timers' } : null)
  const homeGroup = $derived($view.viewId === 'home' && !$detail?.key ? $detail?.group : undefined)
  const board = $derived(homeGroup === 'board' ? entries.find(entry => entry.boardFrame || entry.boardStatus) ?? entries[0] : undefined)
  // Generic readings remain visible when a binding supplies status but no media source.
  const cameras = $derived(homeGroup === 'cameras' ? cameraEntries(entries) : [])
  const cctv = $derived(homeGroup === 'cameras' && cameras.length > 0)
  // Bind to the opening epoch, even if a new snapshot arrives during import. Only the camera wall
  // and the garage follow the live one, so their picture comes back by itself after a lost connection.
  const epoch = $live.epoch
  // A sheet with a layout of its own stays empty while its file is on the way: the plain text cards would flash up
  // and be replaced. They come if the file takes a second, and at once where that layout does not apply.
  let coming = $state.raw(true)
  // If the file fails or takes ten seconds, the sheet says so in place of them.
  let lost = $state.raw(false)
  const lose = () => { lost = true }
  const own = $derived(homeGroup === 'timers' ? useTimerBoard(entries) : homeGroup === 'weather' ? entries.length > 0
    : ['calendar', 'notifications', 'countdown', 'health', 'climate', 'garage', 'locks', 'lunch', 'schedule', 'movies'].includes(homeGroup ?? '')
      || cctv || !!board && !$detail?.boardInfo || entries.length === 1 && entries[0].kind === 'media_player' && ($detail?.key || $detail?.group === 'music'))
  let CalendarAgenda = $state.raw<typeof import('./CalendarAgenda.svelte').default>()
  let NoticeDetail = $state.raw<typeof import('./NoticeDetail.svelte').default>()
  let TimerDetail = $state.raw<typeof import('./TimerDetail.svelte').default>()
  let CountdownDetail = $state.raw<typeof import('./CountdownDetail.svelte').default>()
  let HealthDetail = $state.raw<typeof import('./HealthDetail.svelte').default>()
  let BoardDetail = $state.raw<typeof import('./BoardDetail.svelte').default>()
  let WeatherDetail = $state.raw<typeof import('./WeatherDetail.svelte').default>()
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
  let MovieDetail = $state.raw<typeof import('./MovieDetail.svelte').default>()
  // What the room sheets have below a device: here it takes the place of a card that fills its sheet.
  const followable = $derived($view.viewId === 'home' ? entries.filter(entry => entry.past) : [])
  let past = $state.raw(false)
  const title = $derived(homeGroup === 'movies' ? 'Media & Movies'
    : homeGroup === 'calendar' ? 'Family Calendar' : $detail?.title)

  // A fault takes the content of this sheet only. Its Close stays, and so do Home or the room behind it.
  function onContentFault(error: unknown): void {
    noteFault()
    console.error('Panel sheet faulted', error)
  }
  const retryOf = (_error: unknown, reset: () => void) => reset
</script>

<!-- A sheet or a room covers the header, so its notice stands beside their title too, where it moves nothing. -->
{#snippet old()}{#if $notice}<span class="banner warn" role="status">{$notice}</span>{/if}{/snippet}

<div class="detail" class:cctv class:compact={instrument} bind:this={sheetNode} role="dialog" aria-modal={cctv ? 'true' : undefined} aria-label={title} data-testid="detail" data-entry={$detail?.key ? entries[0]?.kind : undefined}>
  {#if cctv}
    <button type="button" class="exit-cctv" id="detail-back" aria-label="Back to Home" data-testid="back" onclick={() => detail.set(null)}>
      <Icon name="home" />
    </button>
    {@render old()}
  {:else}
    <button type="button" class="sheet-handle" data-sheet-handle data-sheet-close aria-label="Dismiss details"><span></span></button>
    <div class="line">
      <button type="button" class="chip close" id="detail-back" data-testid="back" data-sheet-close>
        <Icon name="close" />Close
      </button>
      <h1 class="grow ell">{title}</h1>
      {@render old()}
      {#if instrument && !$notice}<span class="muted ell">{$route.label}</span>{/if}
      {#if alternate && $view.byGroup[alternate.group]?.length}
        <button type="button" class="chip" data-testid="switch-time" onclick={() => detail.set(alternate)}>{alternate.title}</button>
      {/if}
      {#if followable.length}
        <button type="button" class="chip" data-testid="switch-history" onclick={() => { past = !past }}>{past ? 'Back to now' : 'Last 24 hours'}</button>
      {/if}
      {#if !$detail?.key && !homeGroup}<span class="muted">{entries.length === 1 ? '1 item' : `${entries.length} items`}</span>{/if}
    </div>
  {/if}
  <!-- One sheet holds Timers and Countdown in turn. A fault in one is not a fault in the other. -->
  {#key homeGroup}
  <svelte:boundary onerror={onContentFault}>
  {#if PhotoSettings && photoLive && epoch}
    <PhotoSettings {entries} {epoch} visible={photoEditorVisible} show={value => { photoEditorVisible = value; photoAsking = false }} />
  {/if}
  {#if device && instrument}
    <div class="device-sheet" data-testid="detail-{entries[0].key}">
      <div>{@render device(entries[0])}</div>
    </div>
  {:else if past && followable.length}
    <div class="sheets" data-testid="detail-history">
      {#each followable as entry (entry.key)}<History {entry} title={entry.label} />{/each}
    </div>
  {:else if NowPlaying && entries.length === 1 && entries[0].kind === 'media_player' && ($detail?.key || $detail?.group === 'music')}
    <NowPlaying entry={entries[0]} />
  {:else if homeGroup === 'calendar' && CalendarAgenda}
    <CalendarAgenda {entries} now={$now} weather={$view.byGroup.weather} />
  {:else if BoardDetail && board && !$detail?.boardInfo}
    <BoardDetail frame={board.boardFrame} note={boardNote(board)} now={$now} raw={$live.model?.[board.key]} offline={!!bannerText($live)}
      more={() => $detail && detail.set({ ...$detail, boardInfo: true })} />
  {:else if board && !lost && !$detail?.boardInfo}
    <p class="muted wait" role="status">Opening the board…</p>
  {:else if homeGroup === 'movies' && MovieDetail}
    <MovieDetail {entries} now={$now} initial={$detail?.movie} />
  {:else if homeGroup === 'movies' && !lost}
    <p class="muted wait" role="status">Loading titles…</p>
  {:else if (homeGroup === 'garage' || homeGroup === 'locks') && AccessDetail}
    <AccessDetail {entries} now={$now} group={homeGroup} epoch={$live.epoch} />
  {:else if cctv && CameraDetail}
    <CameraDetail entries={cameras} epoch={$live.epoch} demand={cameraDemand(cameras, $live, $live.epoch, !$themeOpen)} />
  {:else if cctv && !lost}
    <p role="status">Opening cameras…</p>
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
  {:else if lost && own}
    <Lost label={title ?? ''} lost={true} to={$route.label} back={() => detail.set(null)} />
  {:else if !photoEditorVisible && !(coming && own)}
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
      {#if board?.boardFrame}<div class="empty"><History entry={board} /></div>{/if}
    </div>
  {/if}
  {#snippet failed(error, reset)}
    <Lost label={title ?? ''} lost={false} retry={retryOf(error, reset)} to={$route.label} back={() => detail.set(null)} />
  {/snippet}
  </svelte:boundary>
  {/key}
</div>

<style>
  /* Shared by every card detail and room sheet. Home never matches these, so they load here. */
  :global {
    .agenda-days,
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

    .detail > .fail { margin: auto; }

    .full {
      font: var(--title);
      white-space: pre-line;
    }

    /* No taller than Close beside it, also in two lines. */
    :is(.detail, .detail > .line, .roomhead) > .banner { min-height: 0; padding: 4px 16px; font: 500 18px/20px var(--font); }
    /* In the narrow sheet of a device it stands where the room's name was, and leaves the title its width. */
    .compact > .line > .banner { max-width: 48%; }
    .cctv > .banner { position: absolute; z-index: 4; top: 16px; left: 50%; translate: -50%; }

    .portrait { display: flex; height: min(62vh, 650px); }

    /* Not the reading on a Home card, which has the same name. */
    article.fact {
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

    .access-symbol svg { width: 2.8em; height: 2.8em; }

    .room .detail:has(> .sheets.single) h1 { font-size: clamp(20px, 1.5vw, 24px); }

    /* Direct entries already have a title above and a named percentage in Facts. */
    .room .detail[data-entry] .fact > h2,
    .room .detail:is([data-entry='light'], [data-entry='fan'], [data-entry='cover']) .fact > p.muted:has(+ .facts:not(:empty)) {
      display: none;
    }

    /* One device: a centred card as tall as its controls, over the room it belongs to. With a long list opened or closed
     * it stands where KeyRows says, so that the line under the finger stays there. The viewer has no such lists. */
    .frame main .room > .detail.compact:not(.cctv) {
      --top: initial;
      --end: 0px;
      inset: 0;
      width: min(720px, 100% - 2 * var(--inset));
      height: fit-content;
      max-height: calc(100% - var(--sheet-edge) - var(--top, var(--sheet-edge)));
      margin: var(--top, auto) auto auto;
      border-radius: calc(var(--card) + 4px);
    }

    /* A thermostat's slide and four keys in a row need more, and so do controls beside a color wheel or a cover. */
    .frame main .room > .detail.compact:is([data-entry='climate'], :has(.colors, .sleeve)) { width: min(940px, 100% - 2 * var(--inset)); }

    .compact > .line > .muted { max-width: 34%; }

    /* A room loads this file too, for its own Close. */
    .chip.close {
      flex: none;
      align-self: flex-start;
      padding-inline: 16px;
      gap: 7px;
      font: 500 clamp(16px, 1.7vh, 19px)/1.2 var(--font);
    }

    .chip.close svg { width: 22px; height: 22px; }

    .detail .clamp2 { overflow: visible; overflow-wrap: anywhere; -webkit-line-clamp: unset; line-clamp: unset; }

    /* KeyRows keeps a line in its place when its list opens. The browser would do so for the picture beside it. */
    .device-sheet { flex: auto; overflow-y: auto; min-height: 0; overflow-anchor: none; }
    /* Only an open list can make it shorter than its content. The device may take that list away. */
    .device-sheet > div { display: flow-root; margin-bottom: max(0px, var(--end)); }
    .device-sheet > div:has([aria-expanded='true']) { margin-bottom: var(--end); }
    .device-sheet > div > .card { margin: 12px; font: var(--detail); }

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
      border-radius: var(--pill);
      background: transparent;
      touch-action: none;
      cursor: grab;
    }

    .sheet-handle > span { width: 44px; height: 5px; border-radius: 8px; background: var(--muted); opacity: .65; }

    .sheet-handle:active:enabled { transform: none; cursor: grabbing; }

    .sheet-enter { animation: sheet-up .19s cubic-bezier(.2,.8,.25,1); }

    .sheet-settle { transition: transform .14s ease-out; }

    .sheet-exit { position: fixed; inset: 0; z-index: 20; touch-action: none; }

    @keyframes sheet-up { from { transform: translateY(100%); } to { transform: translateY(0); } }

    @media (prefers-reduced-motion: reduce) {
      .sheet-enter { animation: none; }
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
