<script lang="ts">
  import Icon from '../shell/Icon.svelte'
  import type { ScheduleRow } from '../core/school-view.ts'

  // Read-only rows inside the card's one button: text and local outlines, nothing to press.
  let { rows }: { rows: readonly ScheduleRow[] } = $props()
</script>

<span data-testid="schedule-glance">
  {#each rows as row (row.date)}
    <span class="reading schedule-row" data-testid="schedule-row" data-date={row.date}>
      <span class="sched-when">{row.when}</span>
      <span class="val sched-day">{row.day ? `Day ${row.day}` : ''}</span>
      <span class="sched-icons">
        {#each row.icons as icon, at (at)}
          <Icon name={icon} set="subject" />
        {/each}
      </span>
      <span class="muted grow ell">{row.note}</span>
    </span>
  {/each}
</span>
