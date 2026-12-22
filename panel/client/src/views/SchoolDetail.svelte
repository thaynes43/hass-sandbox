<script lang="ts">
  import Facts from './Facts.svelte'
  import LunchDetail from './LunchDetail.svelte'
  import { boardNotices, lunchDetail, pickDay, RELATION_TAG, schoolBoard, STATUS_LABEL, type SchoolEntry } from '../core/school-view.ts'
  import { attributeRows, describe } from '../core/view-model.ts'

  // Read-only: the entries are the live ones the detail sheet already holds.
  let { entries, now }: { entries: readonly SchoolEntry[]; now: number } = $props()

  // Local browsing choices survive refreshes and go away with the sheet.
  let picked: Record<string, string> = $state.raw({})
  let selectedSchool: Record<string, string | undefined> = $state.raw({})

  function chooseSchool(entry: SchoolEntry, school: string | undefined, date: string) {
    const next = lunchDetail(entry, now, school, date)
    if (next) {
      selectedSchool = { ...selectedSchool, [entry.key]: next.school }
      picked = { ...picked, [entry.key]: next.shown.date }
    }
  }
</script>

<div class="school" data-testid="school-detail">
  {#each entries as entry (entry.key)}
    {@const reading = describe(entry, now)}
    {@const lunch = entry.group === 'lunch' ? lunchDetail(entry, now, selectedSchool[entry.key], picked[entry.key]) : null}
    {@const board = entry.group === 'lunch' ? lunch?.board : schoolBoard(entry.schoolDays, now)}
    <article class="card school-entry" data-testid="detail-{entry.key}" data-tone={reading.tone}>
      <h2>{entry.label}</h2>
      {#if entry.lunchMenus}
        <LunchDetail menus={entry.lunchMenus} key={entry.key} label={entry.label} {now} />
      {:else if !board || reading.tone !== 'na'}
        <p class={reading.note ? 'full' : 'big'}>{reading.value}</p>
      {:else if lunch}
        <p class="muted">Current menu unavailable.</p>
      {/if}
      {#if reading.title !== entry.label}
        <p>{reading.title}</p>
      {/if}
      {#if reading.detail}
        <p class="muted">{reading.detail}</p>
      {/if}
      {#if board && !entry.lunchMenus}
        {@const shown = lunch?.shown ?? pickDay(board, picked[entry.key])}
        {#each boardNotices(board) as notice (notice.status)}
          <p class="banner school-notice" data-testid="school-notice-{entry.key}-{notice.status}" data-status={notice.status}>
            {notice.text}
          </p>
        {/each}
        {#if lunch && lunch.schools.length > 1}
          <div class="school-choices" role="group" aria-label="Schools for {entry.label}" data-testid="school-choices-{entry.key}">
            <button type="button" class="chip" class:tint={lunch.school === undefined} aria-pressed={lunch.school === undefined}
              onclick={() => chooseSchool(entry, undefined, shown.date)}>All listed schools</button>
            {#each lunch.schools as school (school)}
              <button type="button" class="chip" class:tint={lunch.school === school} aria-pressed={lunch.school === school}
                onclick={() => chooseSchool(entry, school, shown.date)}>{school}</button>
            {/each}
          </div>
        {/if}
        <div class="school-week" class:lunch-dates={lunch !== null} role="group" aria-label="{lunch ? 'Available dates' : 'Days'} for {lunch?.school ?? entry.label}">
          {#each board.days as day (day.date)}
            <button
              type="button"
              class="school-pick"
              data-testid="school-day-{entry.key}-{day.date || 'undated'}"
              data-when={day.relation}
              data-status={day.status}
              aria-pressed={day === shown}
              onclick={() => {
                picked = { ...picked, [entry.key]: day.date }
                if (lunch) selectedSchool = { ...selectedSchool, [entry.key]: lunch.school }
              }}
            >
              <span class="school-dow">{day.weekday || day.monthDay}</span>
              {#if day.weekday}
                <span class="school-date">{day.monthDay}</span>
              {/if}
              {#if RELATION_TAG[day.relation]}
                <span class="school-tag">{RELATION_TAG[day.relation]}</span>
              {/if}
              {#if !lunch?.school}
                {#each day.rows as row, index (index)}
                  <span class="school-name">{row.title}</span>
                {:else}
                  <span class="school-none">Nothing listed</span>
                {/each}
              {/if}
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
              <p class="school-text">{lunch && !row.text.trim() ? 'No menu reported.' : row.text}</p>
            </div>
          {:else}
            <p class="school-none">Nothing is listed for this day.</p>
          {/each}
        </section>
      {:else if entry.group === 'lunch' && !entry.lunchMenus && reading.tone !== 'na'}
        <p class="school-none">No dated menus reported.</p>
      {/if}
      <Facts rows={attributeRows(entry, now)} />
    </article>
  {:else}
    <p class="card muted">This is no longer reported.</p>
  {/each}
</div>

<style>
  .school-choices { display: flex; flex-wrap: wrap; gap: var(--gap); }
  .school-choices .chip { min-width: 0; max-width: 100%; white-space: normal; overflow-wrap: anywhere; }
  .school-choices .chip:not(.tint) { background: var(--high); }
  .lunch-dates { grid-auto-flow: row; grid-template-columns: repeat(auto-fit, minmax(min(100%, 9rem), 1fr)); }
  @media (max-width: 700px) {
    .lunch-dates + .school-day .school-row { grid-template-columns: minmax(0, 1fr); }
  }
</style>
