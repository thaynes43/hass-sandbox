<script lang="ts">
  import { untrack } from 'svelte'
  import type { Keys } from '../core/first-read.ts'
  import {
    lunchChoice, lunchMonth, lunchMonthLabel, lunchWeek, type LunchAccess, type LunchIntent,
  } from '../core/school-view.ts'
  import type { LunchDay, LunchMenus } from '../core/view-model.ts'
  import FirstRead from './FirstRead.svelte'

  let { menus, keys, key, label, now, request }: {
    menus: LunchMenus
    /** The connection that `request` asks on. */
    keys?: Keys
    key: string
    label: string
    now: number
    request?: (intent: LunchIntent) => Promise<LunchAccess>
  } = $props()

  let access = $state.raw<LunchAccess>()
  let pending = $state.raw<LunchIntent['op'] | ''>('')
  let feedback = $state.raw('')
  let indices = $state.raw<number[]>([])
  // Only a display with controls is given a request. The viewer build leaves the settings out.
  // Between two connections the schools that someone is choosing stay. The rest comes back with the next answer.
  const controls = $derived(import.meta.env.VITE_PANEL_CONTROLS === '1' && (request || access?.choices) ? access : undefined)
  const choices = $derived(controls?.choices)
  const busy = $derived(pending === 'save' || pending === 'settings')
  // Whether the gateway has answered on this connection. Until then nothing can be sent.
  let fresh = $derived((void keys, false))
  const paused = $derived(!request || !fresh)
  const changed = $derived(choices?.some((choice, index) => choice.selected !== indices.includes(index)))
  const selected = $derived(menus.schools.filter((item) => !item.other))
  /** Somebody else has changed the schools. The choice made here is not put on top of that. */
  let outdated = $state.raw(false)
  const current = $derived(!outdated && choices?.filter(choice => choice.selected).length === selected.length &&
    selected.every(item => choices?.some(choice => choice.selected && choice.title === item.title)))

  // Local choices survive refreshes and go away with the sheet.
  let tab = $state.raw('')
  let page = $state.raw(0)
  let pickedMonth = $state.raw<string>()
  let pickedDate = $state.raw<string>()
  // The school a menu was sent for, and its month then. The menu opens when it comes, also late,
  // unless the person has gone to another month by hand.
  let sent = $state.raw<{ school: string; month?: string }>()
  const loading = $derived(pending === 'month' && !feedback && tab === sent?.school)

  const school = $derived(menus.schools.find((item) => item.title === tab))
  const week = $derived(lunchWeek(menus, now, page))
  const publication = $derived(school?.status === 'normal' ? published(controls, school.title) : undefined)
  const month = $derived(school && lunchMonth(menus, school, now, pickedMonth, pickedDate, publication?.month))
  const stale = $derived(selected.filter((item) => item.status === 'stale').map((item) => item.title))
  const missing = $derived(selected.filter((item) => item.status === 'unavailable').map((item) => item.title))

  // A live replacement can carry another display's new month links, or end a
  // gap in the source. Read them without reopening an editor, overwriting a
  // draft or retrying a write.
  let previousMenus = untrack(() => menus)
  let previousKeys = untrack(() => keys)
  $effect(() => {
    const fresh = keys !== previousKeys
    if (!fresh && menus === previousMenus) return
    previousMenus = menus
    previousKeys = keys
    untrack(() => {
      if (fresh) {
        // What was asked belongs to the connection that is over. That a change was lost with it still has to be read.
        // A choice that was not sent stays. A display that only looks now loses it.
        feedback = unconfirmed(pending) || feedback
        if (!keys || !choices) access = undefined
        pending = ''
      } else if (access && !choices) void run({ op: 'read' })
    })
  })

  const unconfirmed = (op: string) => op === 'save' ? 'Could not confirm your school selection.' :
    op === 'month' ? 'Could not confirm the new menu.' : ''
  const REOPEN = ' Reopen Lunch to check.'
  /** Without `access` FirstRead asks, until the gateway says what this display may change. */
  async function read() {
    const own = keys
    if (choices) await resume()
    else {
      const lost = await run({ op: 'read' }, feedback.replace(REOPEN, ''))
      if (lost) throw lost
    }
    if (own === keys) fresh = true
  }

  const chosen = (from: LunchAccess['choices']) => from!.flatMap((choice, index) => choice.selected ? [index] : [])
  /** Another connection. Places in a list mean the same schools only while the list is the same. */
  async function resume() {
    const own = keys
    const next = await request!({ op: 'settings' })
    if (own !== keys) return
    if (!next?.months || !next.choices) throw new Error()
    // Meanwhile somebody may have gone on to a menu.
    if (!choices) access = { revision: next.revision, months: next.months }
    else {
      const same = next.choices.length === choices.length && next.choices.every((choice, index) => choice.title === choices[index].title)
      const now = String(chosen(next.choices))
      if (same && now === String(indices)) feedback = feedback && 'Schools saved.'
      else if (changed && !(same && now === String(chosen(choices)))) {
        outdated = true
        return
      } else if (!changed) indices = chosen(next.choices)
      access = next
    }
  }

  function published(from: LunchAccess | undefined, title?: string) {
    return from?.months.find(item => item.title === title)
  }

  /** Ends with the reason when a read failed or could not be sent. */
  async function run(intent: LunchIntent, text = ''): Promise<Error | undefined> {
    if (import.meta.env.VITE_PANEL_CONTROLS !== '1' || !request || pending) return new Error('unavailable')
    const own = keys
    pending = intent.op
    feedback = text
    outdated = false
    if (intent.op === 'month') sent = { school: intent.school, month: published(access, intent.school)?.month }
    try {
      for (let ask: LunchIntent | undefined = intent; ask;) {
        const result: LunchAccess = await request(ask)
        if (own !== keys) return
        const editor = busy
        // The gateway builds the answer from what it has checked, so only its shape is looked at.
        if (!result?.months || (editor && !result.choices)) throw new Error()
        if (editor) {
          indices = chosen(result.choices)
          tab = ''
          if (intent.op === 'save') feedback = 'Schools saved.'
        } else {
          const month = published(result, sent?.school)?.month
          if (sent && !result.waiting && month !== sent.month) {
            if (tab === sent.school) browse(month)
            sent = undefined
            text = ''
          }
          feedback = result.note ?? text
        }
        access = result
        // The gateway answers once the menu is there. It never sends for it again.
        ask = result.waiting ? { op: 'read', wait: true } : undefined
      }
      pending = ''
    } catch (error) {
      if (own !== keys) return
      pending = ''
      // Only a refused read takes the controls away. A slow or lost answer does not.
      if (intent.op !== 'read') {
        feedback = unconfirmed(intent.op) || 'School settings are unavailable.'
        return run({ op: 'read' }, feedback)
      }
      access = undefined
      return error as Error
    }
  }

  function toggle(index: number) {
    indices = lunchChoice(indices, index)
    feedback = ''
  }

  function open(title: string) {
    if (access?.choices) access = { revision: access.revision, months: access.months }
    if (!pending) feedback = ''
    tab = title
    page = 0
    pickedMonth = pickedDate = undefined
  }

  function browse(to: string | undefined) {
    if (!to) return
    if (tab === sent?.school) sent = undefined
    pickedMonth = to
    pickedDate = undefined
  }
</script>

{#snippet menu(day: LunchDay | undefined, status: string)}
  {#if day?.unreadable}
    <p class="lunch-blank">Menu could not be read.</p>
  {:else if day}
    {#if day.notice}<p class="lunch-note">{day.notice}</p>{/if}
    {#each day.options ?? [] as option, index (index)}
      <p class="lunch-option"><span class="lunch-number">{index + 1}.</span> {option}</p>
    {/each}
    {#if day.includes}<p class="lunch-includes">Includes: {day.includes.join(' & ')}</p>{/if}
  {:else}
    <p class="lunch-blank">{status === 'unavailable' ? 'Menu unavailable' : 'No menu listed'}</p>
  {/if}
{/snippet}

{#if stale.length > 0}
  <p class="banner school-notice" data-status="stale" data-testid="lunch-notice-{key}-stale">
    Stale: menus for {stale.join(' and ')} may be out of date.
  </p>
{/if}
{#if missing.length > 0}
  <p class="banner school-notice" data-status="partial" data-testid="lunch-notice-{key}-unavailable">
    No menus are available for {missing.join(' and ')}.
  </p>
{/if}

<div class="lunch-tabs" role="group" aria-label="Views for {label}" data-testid="lunch-tabs-{key}">
  <button type="button" class="chip" class:tint={!school && !choices} aria-pressed={!school && !choices}
    disabled={busy} onclick={() => open('')}>{week.label}</button>
  {#each menus.schools as item (item.title)}
    <button type="button" class="chip" class:tint={school === item} aria-pressed={school === item}
      disabled={busy} onclick={() => open(item.title)}>{item.title}</button>
  {/each}
  {#if import.meta.env.VITE_PANEL_CONTROLS === '1' && controls}
    <button type="button" class="chip" class:tint={!!choices} aria-pressed={!!choices} data-testid="lunch-settings-{key}"
      disabled={!!pending || paused} onclick={() => { if (!choices || !current) void run({ op: 'settings' }) }}>Settings</button>
  {/if}
  {#if !school && !choices}
    <div class="lunch-more">
      <button type="button" class="chip" aria-label="Previous week" disabled={!week.previous} onclick={() => page--}>‹</button>
      <button type="button" class="chip" aria-label="Next week" disabled={!week.next} onclick={() => page++}>›</button>
    </div>
  {/if}
</div>

{#if import.meta.env.VITE_PANEL_CONTROLS === '1' && (feedback || busy || pending === 'month')}
  <p role="status">{feedback || (pending === 'month' ? 'Loading menu…' : pending === 'save' ? 'Saving schools…' : 'Loading schools…')}</p>
{/if}
{#if import.meta.env.VITE_PANEL_CONTROLS === '1'}
  {#key keys}
    {#if keys && (!access || !fresh)}<FirstRead what="lunch settings" {read} back={keys.back} refused={() => {
      access = undefined
      if (feedback) feedback += REOPEN
    }} />{/if}
  {/key}
{/if}

{#if import.meta.env.VITE_PANEL_CONTROLS === '1' && controls && choices}
  <fieldset class="lunch-settings" disabled={!!pending || !current} data-unsaved={changed ? '' : undefined}>
    <legend>Schools</legend>
    <p>Choose at least one school. Saving changes the lunch menus on all displays.</p>
    {#each choices as choice, index (choice.title)}
      {@const checked = indices.includes(index)}
      <label>
        <input type="checkbox" checked={checked} disabled={checked && indices.length === 1}
          onchange={() => toggle(index)} />
        {choice.title}
      </label>
    {/each}
    <button type="button" class="chip tint" disabled={paused || !changed || !indices.length} data-testid="lunch-save-{key}"
      onclick={() => run({ op: 'save', revision: controls.revision, indices })}>Save schools</button>
  </fieldset>
  {#if !current && !pending}<p role="status">The school list changed. Tap Settings to see the latest selection.</p>{/if}
{:else if !school}
  <div class="lunch-week" role="table" aria-label="{label}, Monday to Friday" data-testid="lunch-week-{key}" data-target={week.target}>
    <div class="lunch-line lunch-head" role="row">
      <span role="columnheader"><span class="lunch-hidden">School</span></span>
      {#each week.days as day (day.date)}
        <span role="columnheader" data-target={day.target || undefined}>{day.weekday} {day.monthDay}</span>
      {/each}
    </div>
    {#each week.schools as row (row.title)}
      <div class="lunch-line" role="row" data-status={row.status}>
        <div role="rowheader">
          {row.title}
          {#if row.status === 'stale'}<span class="school-flag" data-status="stale">Stale</span>{/if}
        </div>
        {#each row.cells as cell (cell.date)}
          <div role="cell" data-date={cell.date} data-label="{cell.weekday} {cell.monthDay}" data-target={cell.target || undefined}>
            {@render menu(cell.day, row.status)}
          </div>
        {/each}
      </div>
    {/each}
  </div>
{/if}

{#if !choices && school && month}
  <div class="lunch-months">
    <button type="button" class="chip" data-testid="lunch-previous-{key}" aria-label="Previous month"
      disabled={!month.previous || loading} onclick={() => browse(month.previous)}>‹</button>
    <p class="school-heading" aria-live="polite" data-testid="lunch-month-{key}" data-month={month.month}>{month.label}</p>
    <button type="button" class="chip" data-testid="lunch-next-{key}" aria-label="Next month"
      disabled={!month.next || loading} onclick={() => browse(month.next)}>›</button>
    {#if import.meta.env.VITE_PANEL_CONTROLS === '1' && controls && publication && (publication.previous || publication.next)}
      <div class="lunch-more" role="group" aria-label="Load another published menu">
        <span>Load a menu for all displays</span>
        {#each ['previous', 'next'] as direction (direction)}
          {@const previous = direction === 'previous'}
          <button type="button" class="chip" data-testid="lunch-load-{direction}-{key}"
            disabled={!!pending || paused || !(previous ? publication.previous : publication.next)}
            onclick={() => run({ op: 'month', revision: controls.revision, school: school.title, direction: previous ? 'previous' : 'next' })}>
            {previous ? 'Before' : 'After'} {lunchMonthLabel(publication.month)}
          </button>
        {/each}
      </div>
    {/if}
  </div>
  <div class="lunch-month" class:weekend={month.weekdays.length === 7} aria-busy={loading} role="group" aria-label="{month.label} for {school.title}">
    {#each month.weekdays as name (name)}
      <span class="lunch-weekday" aria-hidden="true">{name}</span>
    {/each}
    {#each month.weeks as row, at (at)}
      {#each row.cells as cell, column (column)}
        {#if cell}
          <button type="button" class="lunch-date" data-testid="school-day-{key}-{cell.date}"
            data-week={row.current ? 'current' : undefined} aria-pressed={cell.date === month.shown.date}
            aria-current={cell.today ? 'date' : undefined} onclick={() => (pickedDate = cell.date)}>
            <span class="lunch-hidden">{cell.heading}</span>
            <span class="lunch-day" aria-hidden="true">{cell.number}</span>
            {#if cell.day}
              <span class="lunch-brief">{cell.day.unreadable ? 'Could not be read' :
                [cell.day.notice, ...(cell.day.options ?? []).map((option, index) => `${index + 1}. ${option}`)].filter(Boolean).join('\n')}</span>
            {/if}
          </button>
        {:else}
          <span></span>
        {/if}
      {/each}
    {/each}
  </div>
  <section class="school-day" data-testid="school-rows-{key}" data-date={month.shown.date}
    data-when={month.shown.today ? 'today' : ''} aria-label={month.shown.heading}>
    <p class="school-heading">{month.shown.heading}</p>
    <div class="school-row" data-status={school.status}>
      <p class="school-title">
        <span>{school.title}</span>
        {#if school.status === 'stale'}<span class="school-flag" data-status="stale">Stale</span>{/if}
      </p>
      <div class="school-text">{@render menu(month.shown.day, school.status)}</div>
    </div>
  </section>
{:else if !choices && school}
  <p class="school-none">No dated menus reported for {school.title}.</p>
{/if}

<style>
  .lunch-settings { border: 0; padding: 0; margin: 0; min-width: 0; }
  .lunch-settings legend { font: var(--label); }
  .lunch-settings label { display: flex; align-items: center; gap: var(--gap); min-height: 52px; overflow-wrap: anywhere; }
  .lunch-settings input { width: 24px; height: 24px; accent-color: var(--primary); flex-shrink: 0; }
  .lunch-settings button { margin-top: var(--gap); }
  .lunch-more { margin-left: auto; }
  .lunch-tabs, .lunch-months, .lunch-more { display: flex; flex-wrap: wrap; align-items: center; gap: var(--gap); }
  .chip { min-width: 48px; min-height: max(48px, 2.8em); max-width: 100%; font: inherit; white-space: normal; overflow-wrap: anywhere; }
  .chip:not(.tint) { background: var(--high); }
  .chip:disabled { opacity: 0.4; }
  .lunch-hidden { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); }
  /* A day without a menu leaves its width to the others. */
  .lunch-week { display: grid; grid-template-columns: minmax(6em, max-content) repeat(5, minmax(7.5em, auto)); border: 1px solid var(--line); border-radius: var(--control); overflow: hidden; }
  .lunch-line { display: grid; grid-column: 1 / -1; grid-template-columns: subgrid; }
  .lunch-line + .lunch-line { border-top: 1px solid var(--line); }
  .lunch-line > * { padding: 0.55em; overflow-wrap: anywhere; }
  .lunch-week [data-target] { background: var(--selected); color: var(--on-selected); }
  .lunch-option, .lunch-note, .lunch-includes, .lunch-blank { margin: 0 0 0.35em; font-weight: 400; }
  .lunch-number, .lunch-note { font-weight: 700; }
  .lunch-blank { font-style: italic; }
  .school-heading { font: 600 1.2em/1.2 var(--font); }
  .school-title, .school-text { font: inherit; }
  .lunch-month { display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: 8px; }
  .lunch-month[aria-busy='true'] { opacity: 0.4; }
  .lunch-month.weekend { grid-template-columns: repeat(7, minmax(0, 1fr)); }
  .lunch-weekday { font-weight: 600; }
  .lunch-date {
    display: flex; flex-direction: column; gap: 4px; min-height: min(96px, 9vh); padding: 8px 12px; text-align: start;
    border: 3px solid transparent; border-radius: var(--control); background: var(--high); color: var(--ink);
  }
  .lunch-date[data-week='current'] { border-color: var(--line); }
  .lunch-date[aria-current] { border-color: var(--primary); }
  .lunch-date[aria-pressed='true'] { background: var(--selected); color: var(--on-selected); box-shadow: inset 0 0 0 2px var(--primary); }
  .lunch-day { font-weight: 600; }
  .lunch-brief {
    display: -webkit-box; overflow: hidden; white-space: pre-line; overflow-wrap: anywhere;
    -webkit-box-orient: vertical; -webkit-line-clamp: 4; line-clamp: 4;
  }
  @media (max-width: 700px) {
    .lunch-head { display: none; }
    .lunch-week { grid-template-columns: minmax(0, 1fr); }
    .lunch-line > [role='cell']::before { content: attr(data-label); font: var(--label); }
    .lunch-date { min-height: 56px; padding: 4px 8px; }
    .lunch-brief { display: none; }
    .school-row { grid-template-columns: minmax(0, 1fr); }
  }
</style>
