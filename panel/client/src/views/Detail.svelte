<script lang="ts">
  import { onMount, tick } from 'svelte'
  import Photo from './Photo.svelte'
  import BoardFrame from './BoardFrame.svelte'
  import FactCard from './FactCard.svelte'
  import { useTimerBoard } from '../core/timer-view.ts'
  import { hasCalendarReadings } from '../core/agenda.ts'
  import Icon from '../shell/Icon.svelte'
  import { detail, now, view } from '../shell/runtime.ts'
  import NowPlaying from './NowPlaying.svelte'
  import MovieDetail from './MovieDetail.svelte'
  import AccessDetail from './AccessDetail.svelte'
  import ClimateDetail from './ClimateDetail.svelte'
  import CountdownDetail from './CountdownDetail.svelte'
  import CalendarAgenda from './CalendarAgenda.svelte'

  import NoticeDetail from './NoticeDetail.svelte'
  import HealthDetail from './HealthDetail.svelte'
  import TimerDetail from './TimerDetail.svelte'
  import WeatherDetail from './WeatherDetail.svelte'
  import SchoolDetail from './SchoolDetail.svelte'

  // The opener remains mounted behind the sheet, even in a scrolled room.
  const opener = document.activeElement as globalThis.HTMLElement
  onMount(() => {
    document.getElementById('detail-back')?.focus()
    return () => void tick().then(() => opener?.focus({ preventScroll: true }))
  })

  // The sheet reads the live view, so it keeps up with diffs while it is open.
  const entries = $derived.by(() => {
    const target = $detail
    if (!target) return []
    if (target.key) return $view.entries.filter((entry) => entry.key === target.key)
    return $view.byGroup[target.group ?? ''] ?? []
  })
  // Both views stay reachable when the other one occupies the shared Home slot.
  const alternate = $derived($detail?.group === 'timers' ? { group: 'countdown', title: 'Countdown' }
    : $detail?.group === 'countdown' ? { group: 'timers', title: 'Timers' } : null)
  // Home's calendar group with real calendar readings gets the week agenda. Anything else keeps the sheets.
  const agenda = $derived(
    $view.viewId === 'home' && $detail?.group === 'calendar' && !$detail.key && hasCalendarReadings(entries),
  )
</script>

<div class="detail" data-testid="detail">
  <div class="line">
    <button type="button" class="chip" id="detail-back" data-testid="back" onclick={() => detail.set(null)}>
      <Icon name="back" />{$view.viewId === 'home' ? 'Back to Home' : 'Back to room'}
    </button>
    <h1 class="grow ell">{$detail?.title}</h1>
    {#if alternate && $view.byGroup[alternate.group]?.length}
      <button type="button" class="chip" data-testid="switch-time" onclick={() => detail.set(alternate)}>{alternate.title}</button>
    {/if}
    <span class="muted">{entries.length === 1 ? '1 item' : `${entries.length} items`}</span>
  </div>
  {#if entries.length === 1 && entries[0].kind === 'media_player' && ($detail?.key || $detail?.group === 'music')}
    <NowPlaying entry={entries[0]} />
  {:else if agenda}
    <CalendarAgenda {entries} now={$now} weather={$view.byGroup.weather} />
  {:else if $view.viewId === 'home' && $detail?.group === 'movies' && !$detail.key}
    <MovieDetail {entries} now={$now} />
  {:else if $view.viewId === 'home' && ($detail?.group === 'garage' || $detail?.group === 'locks') && !$detail.key}
    <AccessDetail {entries} now={$now} group={$detail.group} />
  {:else if $view.viewId === 'home' && $detail?.group === 'climate' && !$detail.key}
    <ClimateDetail {entries} now={$now} />
  {:else if $view.viewId === 'home' && $detail?.group === 'countdown' && !$detail.key}
    <CountdownDetail {entries} now={$now} />
  {:else if $view.viewId === 'home' && $detail?.group === 'timers' && !$detail.key && useTimerBoard(entries)}
    <TimerDetail {entries} now={$now} />
  {:else if $view.viewId === 'home' && $detail?.group === 'weather' && !$detail.key && entries.some((entry) => entry.forecast?.length)}
    <WeatherDetail {entries} now={$now} />
  {:else if $view.viewId === 'home' && $detail?.group === 'notifications' && !$detail.key}
    <NoticeDetail {entries} now={$now} />
  {:else if $view.viewId === 'home' && $detail?.group === 'health' && !$detail.key}
    <HealthDetail {entries} now={$now} />
  {:else if $view.viewId === 'home' && ($detail?.group === 'lunch' || $detail?.group === 'schedule') && !$detail.key}
    <SchoolDetail {entries} now={$now} />
  {:else}
    <div class="sheets" class:single={entries.length < 2}>
      {#each entries as entry (entry.key)}
        <FactCard {entry} now={$now} />
        {#if entry.boardFrame}
          <article class="card"><BoardFrame frame={entry.boardFrame} /></article>
        {/if}
        {#if entry.photoRevision}
          <article class="card portrait"><Photo revision={entry.photoRevision} /></article>
        {/if}
      {:else}
        <p class="card muted">This is no longer reported.</p>
      {/each}
    </div>
  {/if}
</div>
