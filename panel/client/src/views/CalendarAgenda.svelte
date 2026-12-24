<script lang="ts">
  import { onMount } from 'svelte'
  import CalendarBrowser from './CalendarBrowser.svelte'
  import { calendarEpoch, calendarRequest, link } from '../core/card-actions.ts'
  import { detail } from '../shell/runtime.ts'
  import { calendarSession } from '../core/calendar-session.ts'
  import { weekWeather } from '../core/agenda-weather.ts'
  import type { Entry } from '../core/view-model.ts'

  let { entries, now, weather }: { entries: readonly Entry[]; now: number; weather?: readonly Entry[] } = $props()

  const session = calendarSession(calendarEpoch, calendarRequest)
  onMount(() => session.close)
  // The day of the row that was tapped on Home.
  const day = (detail.get()?.from as globalThis.Element | undefined)?.closest?.<globalThis.HTMLElement>('[data-day]')?.dataset.day ?? ''
  const live = $derived(!!$link && Number.isFinite(now) && session.live())
  $effect(() => {
    if (!live) session.lost()
  })
</script>

<CalendarBrowser {session} {now} start={day} forecast={weekWeather(weather ?? [], now)} week={entries.find(entry => entry.week)?.week} />
