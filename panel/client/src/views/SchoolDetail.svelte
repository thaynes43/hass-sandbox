<script lang="ts">
  import { boardNotices, pickDay, RELATION_TAG, schoolBoard, STATUS_LABEL, type SchoolEntry } from '../core/school-view.ts'
  import { attributeRows, describe } from '../core/view-model.ts'

  // Read-only: the entries are the live ones the detail sheet already holds.
  let { entries, now }: { entries: readonly SchoolEntry[]; now: number } = $props()

  // The day tapped for each entry. It is view state only and goes away with the sheet.
  let picked: Record<string, string> = $state({})
</script>

<div class="school" data-testid="school-detail">
  {#each entries as entry (entry.key)}
    {@const reading = describe(entry, now)}
    {@const board = schoolBoard(entry.schoolDays, now)}
    <article class="card school-entry" data-testid="detail-{entry.key}" data-tone={reading.tone}>
      <h2>{entry.label}</h2>
      <p class={reading.note ? 'full' : 'big'}>{reading.value}</p>
      {#if reading.title !== entry.label}
        <p>{reading.title}</p>
      {/if}
      {#if reading.detail}
        <p class="muted">{reading.detail}</p>
      {/if}
      {#if board}
        {@const shown = pickDay(board, picked[entry.key])}
        {#each boardNotices(board) as notice (notice.status)}
          <p class="banner school-notice" data-testid="school-notice-{entry.key}-{notice.status}" data-status={notice.status}>
            {notice.text}
          </p>
        {/each}
        <div class="school-week" role="group" aria-label="Days for {entry.label}">
          {#each board.days as day (day.date)}
            <button
              type="button"
              class="school-pick"
              data-testid="school-day-{entry.key}-{day.date || 'undated'}"
              data-when={day.relation}
              data-status={day.status}
              aria-pressed={day === shown}
              onclick={() => (picked[entry.key] = day.date)}
            >
              <span class="school-dow">{day.weekday || day.monthDay}</span>
              {#if day.weekday}
                <span class="school-date">{day.monthDay}</span>
              {/if}
              {#if RELATION_TAG[day.relation]}
                <span class="school-tag">{RELATION_TAG[day.relation]}</span>
              {/if}
              {#each day.rows as row, index (index)}
                <span class="school-name">{row.title}</span>
              {:else}
                <span class="school-none">Nothing listed</span>
              {/each}
              {#if day.status === 'stale' || day.status === 'partial'}
                <span class="school-flag" data-status={day.status}>{STATUS_LABEL[day.status]}</span>
              {/if}
            </button>
          {/each}
        </div>
        <section
          class="school-day"
          data-testid="school-rows-{entry.key}"
          data-date={shown.date}
          data-when={shown.relation}
          aria-label={shown.heading}
        >
          <p class="school-heading">{shown.heading}</p>
          {#each shown.rows as row, index (index)}
            <div class="school-row" data-status={row.status}>
              <p class="school-title">
                <span>{row.title}</span>
                {#if row.status !== 'normal'}
                  <span class="school-flag" data-status={row.status}>{STATUS_LABEL[row.status]}</span>
                {/if}
              </p>
              <p class="school-text">{row.text}</p>
            </div>
          {:else}
            <p class="school-none">Nothing is listed for this day.</p>
          {/each}
        </section>
      {:else if entry.schoolDays}
        <p class="school-none" data-testid="school-empty-{entry.key}">No days are listed for this week.</p>
      {/if}
      <dl class="facts">
        {#each attributeRows(entry, now) as [name, value] (name)}
          <dt class="muted">{name}</dt>
          <dd>{value}</dd>
        {/each}
      </dl>
    </article>
  {:else}
    <p class="card muted">This is no longer reported.</p>
  {/each}
</div>
