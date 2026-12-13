<script lang="ts">
  import { hrefFor } from '../core/router.ts'
  import { session, transport } from '../shell/runtime.ts'

  let { slotId }: { slotId: string } = $props()

  const live = session.state

  // Fixed-size fixture summaries. Real feature content arrives with its own story.
  const SUMMARIES: Record<string, { title: string; detail: string; routeId: string }> = {
    'home.rooms': { title: 'Rooms', detail: 'Kitchen', routeId: 'rooms' },
    'home.calendar': { title: 'Calendar', detail: 'Fixture placeholder', routeId: 'feature.calendar' },
    'home.timers': { title: 'Timers', detail: 'Fixture placeholder', routeId: 'feature.timers' },
    'home.status': { title: 'Panel', detail: '', routeId: 'diagnostics' },
  }
  const summary = $derived(SUMMARIES[slotId])
</script>

{#if summary}
  <a class="card stack tile" href={hrefFor(summary.routeId)} data-slot={slotId}>
    <span class="title">{summary.title}</span>
    <span class="muted">
      {slotId === 'home.status' ? `${$live.phase} · ${transport === 'ws' ? 'gateway' : 'fixture data'}` : summary.detail}
    </span>
  </a>
{/if}
