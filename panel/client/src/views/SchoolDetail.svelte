<script lang="ts">
  import { cardEpoch, cardRequest } from '../core/card-actions.ts'
  import { session } from '../shell/runtime.ts'
  import Facts from './Facts.svelte'
  import LunchDetail from './LunchDetail.svelte'
  import Icon from '../shell/Icon.svelte'
  import { classLine, rotationMatrix } from '../core/schedule-detail.ts'
  import {
    boardNotices, dayOff, lunchDetail, lunchHeading, pickDay, RELATION_TAG, schoolBoard, STATUS_LABEL, type LunchAccess, type LunchIntent, type SchoolEntry,
  } from '../core/school-view.ts'
  import { attributeRows } from '../core/attribute-rows.ts'
  import { readSchool } from '../core/school-wire.ts'
  import { describe } from '../core/view-model.ts'

  let { entries: reported, now }: { entries: readonly SchoolEntry[]; now: number } = $props()
  const entries = $derived(reported.map(readSchool))

  // Capture once. A session change leaves this sheet read-only until reopened.
  const epoch = import.meta.env.VITE_PANEL_CONTROLS === '1' ? cardEpoch() : undefined
  const live = session.state
  const granted = $derived(import.meta.env.VITE_PANEL_CONTROLS === '1' && epoch !== undefined && $live.epoch === epoch && cardEpoch() === epoch)

  async function request(intent: LunchIntent): Promise<LunchAccess> {
    if (epoch === undefined || !granted || cardEpoch() !== epoch) throw new Error('unavailable')
    return cardRequest<LunchAccess>('lunch', epoch, intent)
  }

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
    {@const matrix = entry.group === 'schedule' ? rotationMatrix(entry, now) : null}
    {#if entry.group === 'schedule' && (matrix || board)}
      {@const selected = picked[entry.key]}
      {@const shown = board && (!matrix || (selected && selected !== 'rotation')) ? pickDay(board, selected) : null}
      <article class="card school-entry timetable" data-testid="detail-{entry.key}">
        <div class="schedule-head">
          <h2>{entry.label}</h2>
          {#if matrix?.partial || board?.partial}
            <p class="school-flag" data-status="partial" data-testid="school-notice-{entry.key}-partial">Partial · Some classes may be missing</p>
          {/if}
        </div>
        {#if board}
          <div class="schedule-dates" role="group" aria-label="Schedule views for {entry.label}">
            {#if matrix}
              <button type="button" aria-pressed={!shown} data-testid="school-rotation-{entry.key}"
                onclick={() => picked = { ...picked, [entry.key]: 'rotation' }}>
                <span>Rotation</span><span>All 6 days</span>
              </button>
            {/if}
            {#each board.days as day (day.date)}
              {@const listed = dayOff(entry, day.date) || (day.rows[0]?.title ?? 'Nothing listed')}
              <button type="button" data-testid="school-day-{entry.key}-{day.date}" data-when={day.relation}
                aria-pressed={day === shown} aria-label="{day.heading} · {listed}"
                onclick={() => picked = { ...picked, [entry.key]: day.date }}>
                <span>{RELATION_TAG[day.relation] || day.weekday} · {day.monthDay}</span>
                <span>{listed}</span>
              </button>
            {/each}
          </div>
        {/if}
        {#if shown}
          {@const off = dayOff(entry, shown.date)}
          <section class="selected-date" data-testid="school-rows-{entry.key}" data-date={shown.date}
            data-when={shown.relation} aria-label={shown.heading}>
            <p class="schedule-heading">{shown.heading}</p>
            {#if off}<p class="day-label">{off}</p>{/if}
            {#each off ? [] : shown.rows as row, index (index)}
              <p class="day-label">{row.title}</p>
              {#if row.classLines}
                <div class="class-list" role="list">
                  {#each row.classLines.split('\n') as line, at (at)}
                    {@const item = classLine(line)}
                    <p role="listitem"><span>{item.prefix}</span>{item.name}</p>
                  {/each}
                </div>
              {:else}
                <p>{row.text || 'No classes listed.'}</p>
              {/if}
            {:else}
              {#if !off}<p class="muted">Nothing is listed for this day.</p>{/if}
            {/each}
          </section>
        {:else if matrix}
          <div class="cycle" role="table" aria-label="Six-day rotation" data-testid="school-matrix-{entry.key}">
            <div role="row">
              <span role="columnheader">Period</span>
              {#each matrix.columns as column (column.day)}
                <div role="columnheader" data-tag={column.tag}>
                  Day {column.day}
                  {#if column.tag}<span>{column.tag}</span>{/if}
                </div>
              {/each}
            </div>
            {#each matrix.periods as period (period)}
              <div role="row">
                <span role="rowheader">{period}</span>
                {#each matrix.columns as column (column.day)}
                  <div role="cell" data-tag={column.tag}>
                    {#each column.cells.get(period) ?? [] as block, at (at)}
                      <span class="subject"><Icon name={block.icon} set="subject" />{block.name}</span>
                    {:else}
                      <span class="muted">–</span>
                    {/each}
                  </div>
                {/each}
              </div>
            {/each}
          </div>
          <div class="legend" data-testid="school-legend-{entry.key}">
            <span>Icons</span>
            {#each matrix.legend as block, at (at)}
              <span class="subject"><Icon name={block.icon} set="subject" />{block.name}</span>
            {/each}
          </div>
        {/if}
        <Facts rows={attributeRows(entry, now)} />
      </article>
    {:else}
      <article class="card school-entry" data-testid="detail-{entry.key}" data-tone={reading.tone}>
        <h2>{entry.label}</h2>
        {#if entry.group === 'lunch' && lunchHeading(entry, now)}
          <p data-testid="lunch-heading-{entry.key}">{lunchHeading(entry, now)}</p>
        {/if}
        {#if entry.lunchMenus}
          <LunchDetail menus={entry.lunchMenus} key={entry.key} label={entry.label} {now}
            request={import.meta.env.VITE_PANEL_CONTROLS === '1' && granted ? request : undefined} />
        {:else if !board || reading.tone !== 'na'}
          <p class="{reading.note ? 'full' : 'big'}">{reading.value}</p>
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
    {/if}
  {:else}
    <p class="card muted">This is no longer reported.</p>
  {/each}
</div>

<style>
  /* Shared with LunchDetail, which only this view mounts. */
  :global {
    /* Lunch and Schedule detail: the week by date, one day in full (OP1158, OP1159). */
    .school {
      display: flex;
      flex: 1;
      flex-direction: column;
      gap: var(--gap);
      min-height: 0;
      overflow-y: auto;
      touch-action: pan-y;
    }

    .school-entry {
      display: flex;
      flex: none;
      flex-direction: column;
      gap: 12px;
      overflow-wrap: anywhere;
    }

    .school-entry > .facts {
      padding-top: 12px;
      border-top: 1px solid var(--line);
    }

    .school-entry > .facts:empty {
      display: none;
    }

    .school-notice,
    .school-flag {
      background: var(--attention);
      color: var(--on-attention);
    }

    .school-notice[data-status='stale'],
    .school-flag[data-status='stale'] {
      background: var(--error);
      color: var(--on-error);
    }

    /* One column per date, so seven days share the width and an extra date still fits. */
    .school-week {
      display: grid;
      grid-auto-flow: column;
      grid-auto-columns: minmax(0, 1fr);
      gap: 12px;
    }

    .school-pick {
      display: flex;
      flex-direction: column;
      align-items: flex-start;
      gap: 6px;
      min-height: 112px;
      padding: 12px 16px;
      border: 3px solid transparent;
      border-radius: var(--control);
      background: var(--high);
      font: var(--detail);
      overflow-wrap: anywhere;
    }

    .school-pick[data-when='today'] {
      border-color: var(--primary);
    }

    .school-pick[data-when='earlier'],
    .school-pick[data-when='undated'] {
      border-color: var(--line);
      border-style: dashed;
    }

    .school-pick[aria-pressed='true'] {
      background: var(--selected);
      color: var(--on-selected);
    }

    .school-dow {
      font: var(--title);
      letter-spacing: -0.01em;
    }

    .school-date,
    .school-name {
      font: var(--label);
    }

    .school-tag,
    .school-flag {
      padding: 2px 12px;
      border-radius: var(--pill);
      font: var(--label);
    }

    .school-tag {
      background: var(--primary);
      color: var(--on-primary);
    }

    .school-none {
      color: var(--muted);
      font-style: italic;
    }

    .school-pick[aria-pressed='true'] > .school-none {
      color: inherit;
    }

    .school-day {
      display: flex;
      flex-direction: column;
      gap: 16px;
      padding: 20px 24px;
      border: 3px solid var(--line);
      border-radius: var(--control);
    }

    .school-day[data-when='today'] {
      border-color: var(--primary);
    }

    .school-heading {
      font: var(--value);
      letter-spacing: -0.015em;
    }

    .school-row {
      display: grid;
      grid-template-columns: minmax(0, 360px) minmax(0, 1fr);
      gap: 8px 32px;
      align-items: start;
      padding-top: 16px;
      border-top: 1px solid var(--line);
    }

    .school-title {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 8px 12px;
      font: var(--title);
      letter-spacing: -0.01em;
    }

    .school-text {
      font: 400 26px/34px var(--font);
      white-space: pre-line;
    }

    .school-row[data-status='stale'] > .school-text {
      color: var(--muted);
    }
  }

  .school-choices { display: flex; flex-wrap: wrap; gap: var(--gap); }
  .school-choices .chip { min-width: 0; max-width: 100%; white-space: normal; overflow-wrap: anywhere; }
  .school-choices .chip:not(.tint) { background: var(--high); }
  .lunch-dates { grid-auto-flow: row; grid-template-columns: repeat(auto-fit, minmax(min(100%, 9rem), 1fr)); }
  @media (max-width: 700px) {
    .lunch-dates + .school-day .school-row { grid-template-columns: minmax(0, 1fr); }
  }

  .timetable {
    --unit: clamp(12px, 0.99vw, 18px);
    gap: 0.8em;
    padding: 1em;
    font: 500 var(--unit)/1.25 var(--font);
  }
  .schedule-head, .legend, .subject {
    display: flex;
    align-items: center;
    gap: 0.45em;
  }
  .schedule-head { flex-wrap: wrap; justify-content: space-between; }
  .schedule-head h2, .schedule-heading { font: 600 1.35em/1.2 var(--font); }
  .schedule-head .school-flag { font: inherit; padding: 0.3em 0.8em; }
  .schedule-dates {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(min(100%, 7.5em), 1fr));
    gap: 0.45em;
  }
  .schedule-dates button {
    display: grid;
    align-content: center;
    gap: 0.22em;
    min-width: 0;
    min-height: max(48px, 3.6em);
    padding: 0.4em;
    border-radius: 0.65em;
    text-align: center;
    background: var(--high);
  }
  .schedule-dates button span:first-child { font-size: 0.9em; }
  .schedule-dates button span:last-child { font-weight: 650; }
  .schedule-dates [data-when='today'] { box-shadow: inset 0 0 0 2px var(--primary); }
  /* Today keeps its ring over the light of a press. */
  .schedule-dates [data-when='today']:active { box-shadow: inset 0 0 0 2px var(--primary), inset 0 0 0 50vmax color-mix(in srgb, currentColor 18%, transparent); }
  .schedule-dates [aria-pressed='true'] { background: var(--primary); color: var(--on-primary); }
  .cycle { display: grid; gap: 0.26em; }
  .cycle [role='row'] {
    display: grid;
    grid-template-columns: 4.5em repeat(6, minmax(0, 1fr));
    gap: 0.26em;
  }
  .cycle [role='row'] > * {
    display: grid;
    align-content: center;
    gap: 0.2em;
    min-width: 0;
    min-height: 2.48em;
    padding: 0.4em 0.55em;
    border-radius: 0.45em;
    background: var(--high);
  }
  .cycle [role='row'] > span { text-align: center; color: var(--primary); padding-inline: 0.2em; }
  .cycle [role='row'] > [role='columnheader'] { font-weight: 700; }
  .cycle [role='columnheader'] span { font-weight: 500; font-size: 0.88em; }
  .cycle [role='row'] > [data-tag]:not([data-tag='']) { background: var(--selected); color: var(--on-selected); }
  .cycle [role='row'] > [data-tag='Today'][role='columnheader'] { background: var(--primary); color: var(--on-primary); }
  .cycle [role='row'] > [data-tag='Today'][role='cell'] { box-shadow: inset 3px 0 var(--primary); }
  .subject :global(svg) { flex: none; width: 1.45em; height: 1.45em; color: var(--primary); }
  .legend {
    flex-wrap: wrap;
    gap: 0.55em 1.2em;
    border-top: 1px solid var(--line);
    padding-top: 0.8em;
    font-size: 0.95em;
  }
  .legend > span:first-child { color: var(--muted); }
  .selected-date { font-size: 1.22em; padding: 0.45em; }
  .day-label { color: var(--primary); font-size: 1.1em; margin: 0.3em 0 0.7em; }
  .class-list { columns: 2 24em; column-gap: 2em; }
  .class-list p { border-top: 1px solid var(--line); padding: 0.64em 0; break-inside: avoid; }
  .class-list span { color: var(--muted); font-weight: 400; }
  @media (max-width: 900px) {
    .subject { flex-wrap: wrap; }
    .cycle [role='row'] > * { padding-inline: 0.25em; }
  }
</style>
