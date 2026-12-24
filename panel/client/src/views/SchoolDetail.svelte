<script lang="ts">
  import { cardRequest, link } from '../core/card-actions.ts'
  import { sheetKeys } from '../core/first-read.ts'
  import Facts from './Facts.svelte'
  import LunchDetail from './LunchDetail.svelte'
  import Icon from '../shell/Icon.svelte'
  import { dated, lunchHeading, type LunchAccess, type LunchIntent } from '../core/school-view.ts'
  import { attributeRows } from '../core/attribute-rows.ts'
  import { describe, type Entry, type SchoolClass } from '../core/view-model.ts'

  let { entries, now }: { entries: readonly Entry[]; now: number } = $props()

  // Each session has settings of its own. Between two of them the menus stay, read only.
  const keys = import.meta.env.VITE_PANEL_CONTROLS === '1' ? sheetKeys(link) : undefined
  const granted = $derived((void $link, $keys && !$keys.over))

  const request = (intent: LunchIntent) => cardRequest<LunchAccess>('lunch', $keys!.epoch, intent)

  // The chosen day survives refreshes and goes away with the sheet.
  let picked: Record<string, string> = $state.raw({})
</script>

{#snippet head(entry: Entry, day: string, partial?: boolean)}
  <div class="schedule-head">
    <h2>{entry.label}</h2>
    {#if day}<p data-testid="lunch-heading-{entry.key}">{day}</p>{/if}
    {#if partial}
      <p class="school-flag" data-status="partial" data-testid="school-notice-{entry.key}-partial">Partial · Some classes may be missing</p>
    {/if}
    <p class="muted" data-testid="school-updated-{entry.key}">{entry.schoolUpdated}</p>
  </div>
{/snippet}

{#snippet subject({ icon, name, who, quiet }: SchoolClass)}
  <span class="subject" data-quiet={quiet}><Icon name={icon} set="subject" /><span>{name} <span>{who}</span></span></span>
{/snippet}

<div class="school" data-testid="school-detail">
  {#each entries as entry (entry.key)}
    {@const reading = describe(entry, now)}
    {@const { schoolDays: listed = [], scheduleCycle: cycle } = entry}
    {@const sheet = dated(entry.scheduleSheet, now)}
    {#if cycle || sheet}
      {@const selected = picked[entry.key]}
      {@const dayOf = (wanted?: string) => sheet?.days.find(({ date }) => date === wanted)}
      {@const day = !cycle || (selected && selected !== 'rotation') ? dayOf(selected) ?? dayOf(sheet?.shown) : null}
      {@const rows = listed.filter(({ date }) => date === day?.date)}
      <article class="card school-entry timetable" data-testid="detail-{entry.key}">
        {@render head(entry, '', [...listed, cycle].some(item => item?.status === 'partial'))}
        {#if sheet?.days.length}
          <div class="schedule-dates" role="group" aria-label="Schedule views for {entry.label}">
            {#if cycle}
              <button type="button" aria-pressed={!day} data-testid="school-rotation-{entry.key}"
                onclick={() => picked = { ...picked, [entry.key]: 'rotation' }}>
                <span>Rotation</span><span>All 6 days</span>
              </button>
            {/if}
            {#each sheet.days as { date, when, name, heading } (date)}
              {@const title = listed.find(row => row.date === date)?.title ?? 'Nothing listed'}
              <button type="button" data-testid="school-day-{entry.key}-{date}" data-when={when}
                aria-pressed={date === day?.date} aria-label="{heading} · {title}"
                onclick={() => picked = { ...picked, [entry.key]: date }}>
                <span>{name}</span>
                <span>{title}</span>
              </button>
            {/each}
          </div>
        {/if}
        {#if day}
          <section class="selected-date" data-testid="school-rows-{entry.key}" data-date={day.date}
            data-when={day.when} aria-label={day.heading}>
            <p class="schedule-heading">{day.heading}</p>
            {#each rows as row, index (index)}
              <p class="day-label">{row.title}</p>
              {#if row.note}<p>{row.note}</p>{/if}
              {#if row.classes}
                <div class="class-list" role="list">
                  {#each row.classes as item, at (at)}
                    <div role="listitem"><span>{item.period}</span>{@render subject(item)}<span>{item.time}</span></div>
                  {/each}
                </div>
              {:else if !row.note}
                <p>{row.text || 'No classes listed.'}</p>
              {/if}
            {:else}
              <p class="muted">Nothing is listed for this day.</p>
            {/each}
          </section>
        {:else if cycle}
          <div class="cycle" role="table" aria-label="Six-day rotation" data-testid="school-matrix-{entry.key}">
            <div role="row">
              <span role="columnheader">Period</span>
              {#each { length: cycle.days.length }, index}
                {@const tag = sheet?.tags[index]}
                <div role="columnheader" data-tag={tag}>
                  Day {index + 1}
                  {#if tag}<span>{tag}</span>{/if}
                </div>
              {/each}
            </div>
            {#each { length: cycle.periods }, row}
              <div role="row">
                <span role="rowheader">{row + 1}</span>
                {#each cycle.days as classes, index (index)}
                  <div role="cell" data-tag={sheet?.tags[index]}>
                    {#each classes.filter(item => Number(item.period) === row + 1) as item, at (at)}
                      {@render subject(item)}
                    {:else}
                      <span class="muted">–</span>
                    {/each}
                  </div>
                {/each}
              </div>
            {/each}
          </div>
          {#if sheet}
            <div class="legend" data-testid="school-legend-{entry.key}">
              <span>Icons</span>
              {#each sheet.legend as item, at (at)}
                {@render subject({ ...item, who: item.course })}
              {/each}
            </div>
          {/if}
        {/if}
        <Facts rows={attributeRows(entry, now)} />
      </article>
    {:else}
      <article class="card school-entry" class:lunch={entry.lunchMenus} data-testid="detail-{entry.key}" data-tone={reading.tone}>
        {@render head(entry, entry.group === 'lunch' ? lunchHeading(entry, now) : '')}
        {#if entry.lunchMenus}
          <LunchDetail menus={entry.lunchMenus} keys={$keys} key={entry.key} label={entry.label} {now}
            request={import.meta.env.VITE_PANEL_CONTROLS === '1' && granted ? request : undefined} />
        {:else}
          <p class="{reading.note ? 'full' : 'big'}">{reading.value}</p>
        {/if}
        {#if reading.title !== entry.label}
          <p>{reading.title}</p>
        {/if}
        {#if reading.detail}
          <p class="muted">{reading.detail}</p>
        {/if}
        {#if entry.group === 'lunch' && !entry.lunchMenus && reading.tone !== 'na'}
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

    .school-flag {
      padding: 2px 12px;
      border-radius: var(--pill);
      font: var(--label);
    }

    .school-none {
      color: var(--muted);
      font-style: italic;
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

  .timetable, .lunch {
    --unit: clamp(12px, 0.99vw, 18px);
    gap: 0.8em;
    padding: 1em;
    font: 500 var(--unit)/1.25 var(--font);
  }
  .lunch { --unit: clamp(13px, 1.1vw, 21px); }
  .schedule-head, .legend, .subject, .class-list > div {
    display: flex;
    align-items: center;
    gap: 0.45em;
  }
  .schedule-head { flex-wrap: wrap; gap: 0.3em 1em; }
  .schedule-head h2, .schedule-heading { font: 600 1.35em/1.2 var(--font); }
  .schedule-head .school-flag { font: inherit; padding: 0.3em 0.8em; }
  .schedule-head > :last-child { margin-left: auto; }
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
    min-height: 2.65em;
    padding: 0.2em 0.55em;
    border-radius: 0.45em;
    background: var(--high);
  }
  .cycle [role='row'] > span { text-align: center; color: var(--primary); padding-inline: 0.2em; }
  .cycle [role='row'] > [role='columnheader'] { font-weight: 700; }
  .cycle [role='columnheader'] span { font-weight: 500; font-size: 0.88em; }
  .cycle [role='row'] > [data-tag]:not([data-tag='']) { background: var(--selected); color: var(--on-selected); }
  .cycle [role='row'] > [data-tag='Today'][role='columnheader'] { background: var(--primary); color: var(--on-primary); }
  .cycle [role='row'] > [data-tag='Today'][role='cell'] { box-shadow: inset 3px 0 var(--primary); }
  .subject :global(svg) { flex: none; width: 1.7em; height: 1.7em; color: var(--primary); }
  .subject span span { display: block; font: 400 0.83em/1.2 var(--font); opacity: 0.8; }
  /* Lunch and Advisory are there, one step behind the classes. */
  .subject[data-quiet] { font-weight: 400; }
  .subject[data-quiet] :global(svg) { color: inherit; opacity: 0.6; }
  .legend {
    flex-wrap: wrap;
    gap: 0.55em 1.2em;
    border-top: 1px solid var(--line);
    padding-top: 0.8em;
    font-size: 0.95em;
  }
  .legend span span span { display: inline; }
  .legend > span:first-child { color: var(--muted); }
  .selected-date { font-size: 1.22em; padding: 0.45em; }
  .day-label { color: var(--primary); font-size: 1.1em; margin: 0.3em 0 0.7em; }
  .class-list { columns: 2 24em; column-gap: 2em; }
  .class-list > div { border-top: 1px solid var(--line); min-height: 3.3em; break-inside: avoid; }
  .class-list > div > :first-child { width: 1.4em; color: var(--primary); }
  .class-list div > :last-child { margin-left: auto; color: var(--muted); font-weight: 400; }
  @media (max-width: 900px) {
    .subject { flex-wrap: wrap; }
    .cycle [role='row'] > * { padding-inline: 0.25em; }
  }
</style>
