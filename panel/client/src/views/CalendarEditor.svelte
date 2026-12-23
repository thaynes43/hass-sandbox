<script lang="ts">
  import { untrack } from 'svelte'
  import {
    deleteText, draft, formFor, when, writeBody, type CalendarEvent, type CalendarSource, type Form, type Page,
  } from '../core/calendar-range.ts'
  import { devicePress } from './device-press.ts'

  let { page, calendar, calendars, event, date, pending, live, choose, save, back }: {
    page: Page; calendar: CalendarSource; calendars: CalendarSource[]; event?: CalendarEvent; date: string
    choose: (calendar: CalendarSource) => void
    pending: boolean; live: boolean; save: (body: Record<string, unknown>) => Promise<void>; back: () => void
  } = $props()

  let editing = $state.raw(untrack(() => !event))
  let confirming = $state.raw(false)
  const SCOPES = [['one', 'Only this one'], ['future', 'This and later'], ['all', 'Whole series']]
  let scope = $state.raw('one')
  let form = $state.raw(untrack(() => formFor(date, event)))
  const change = (part: Partial<Form>) => { form = { ...form, ...part } }
  const fields = $derived(editing ? draft(form) : undefined)
  const body = $derived(writeBody(page, calendar, event, fields, confirming, scope))
  const { press, move, cancel, keyPress, invoke } = devicePress()

  function action(): (() => void) | undefined {
    const selected = body
    if (!selected || !live || pending) return
    return () => {
      if (live && !pending && body === selected) void save(selected)
    }
  }

  function dismiss(): void {
    if (!event || (!editing && !confirming)) return back()
    editing = confirming = false
    scope = 'one'
    form = formFor(date, event)
  }
</script>

<div class="editor" data-testid="calendar-editor">
  <div class="tools">
    <button type="button" class="chip" disabled={pending} onclick={dismiss}>
      {editing || confirming ? 'Cancel' : 'Back to dates'}
    </button>
    <h2>{!event ? 'Add event' : calendar.label}{event?.recurring ? ' · ' + (event.repeat || 'Repeats') : ''}</h2>
    {#if pending}<span role="status">Checking calendar…</span>{/if}
  </div>
  {#if editing}
    <div class="card fields">
      {#if event}
        <h2>{event.recurring ? 'Edit this occurrence' : 'Edit event'}</h2>
      {:else}
        <div class="tools" role="group" aria-label="Calendar">
          {#each calendars as item (item.source)}
            <button type="button" class="chip" class:tint={item === calendar} aria-pressed={item === calendar} disabled={pending}
              onclick={() => choose(item)}>{item.label}</button>
          {/each}
        </div>
      {/if}
      <button type="button" class="chip" class:tint={form.allDay} aria-pressed={form.allDay} disabled={pending}
        onclick={() => change({ allDay: !form.allDay })}>All day {form.allDay ? 'on' : 'off'}</button>
      <label class="wide">Title <input maxlength="120" autocomplete="off" bind:value={() => form.title, title => change({ title })} disabled={pending} /></label>
      <label>Start date <input type="date" bind:value={() => form.start, start => change({ start })} disabled={pending} /></label>
      <label>{form.allDay ? 'Last day included' : 'End date'} <input type="date" bind:value={() => form.end, end => change({ end })} disabled={pending} /></label>
      {#if !form.allDay}
        <label>Start time · New York <input type="time" bind:value={() => form.from, from => change({ from })} disabled={pending} /></label>
        <label>End time · New York <input type="time" bind:value={() => form.to, to => change({ to })} disabled={pending} /></label>
      {/if}
      <label>Location <input maxlength="120" autocomplete="off" bind:value={() => form.location, location => change({ location })} disabled={pending} /></label>
      <label>Notes <input maxlength="120" autocomplete="off" bind:value={() => form.notes, notes => change({ notes })} disabled={pending} /></label>
      {#if form.title && (!fields || (!body && !event))}
        <p class="wide muted">{fields ? 'Open the month of that date first.'
          : 'Enter 1 to 42 days. End after the start and avoid skipped or repeated clock times.'}</p>
      {/if}
    </div>
  {:else if event}
    <article class="card facts">
      <span class="muted">Event</span><h2>{event.title || 'Untitled event'}</h2>
      <span class="muted">When</span><p>{when(event)}</p>
      {#if event.location}<span class="muted">Location</span><p>{event.location}</p>{/if}
      {#if event.notes}<span class="muted">Notes</span><p class="notes">{event.notes}</p>{/if}
    </article>
    {#if confirming}
      {#if event.recurring}
        <div class="tools" role="group" aria-label="What to delete">
          {#each SCOPES as [value, label] (value)}
            <button type="button" class="chip" class:tint={scope === value} aria-pressed={scope === value} disabled={pending}
              onclick={() => scope = value}>{label}</button>
          {/each}
        </div>
      {/if}
      <p role="alert">{deleteText(event, scope)} This cannot be undone.</p>
    {:else}
      <div class="tools">
        {#if event.edit}
          <button type="button" class="chip primary" disabled={!live} onclick={() => editing = true}>
            {event.recurring ? 'Edit this occurrence' : 'Edit'}
          </button>
        {/if}
        {#if event.remove}
          <button type="button" class="chip danger" disabled={!live} onclick={() => confirming = true}>Delete…</button>
        {/if}
        {#if !event.edit}<p class="muted">{calendar.source === 'family' ? 'Use Google Calendar to change it.' : 'View only'}</p>{/if}
      </div>
    {/if}
  {/if}
  {#if editing || confirming}
    <div class="tools commit">
      <button type="button" class="chip" class:danger={confirming} class:primary={!confirming}
        data-testid="calendar-submit" disabled={!live || !body || pending}
        onpointerdown={e => press(e, action())} onpointermove={move} onpointercancel={cancel} onblur={cancel}
        onkeydown={e => keyPress(e, action())} onclick={e => invoke(e, action())}>
        {confirming ? (scope === 'all' ? 'Delete the whole series' : scope === 'future' ? 'Delete this and later' : 'Confirm delete') : event ? 'Save changes' : 'Add event'}
      </button>
    </div>
  {/if}
</div>

<style>
  .editor {
    display: flex; flex-direction: column; gap: var(--gap); width: min(100%, 960px); margin-inline: auto;
    font: var(--body); overflow-wrap: anywhere;
  }
  .tools { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }
  .commit { justify-content: flex-end; }
  .editor .card { flex: none; min-height: auto; }
  .fields {
    display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px 20px; align-items: center;
  }
  .fields > button { justify-self: end; }
  .notes { white-space: pre-line; }
  .wide { grid-column: 1 / -1; }
  label { display: grid; gap: 4px; font: var(--detail); }
  input {
    box-sizing: border-box; width: 100%; min-width: 0; min-height: 48px; padding: 8px;
    color: inherit; background: var(--canvas); border: 1px solid var(--line); border-radius: var(--control);
    font: var(--label);
  }
  .chip { min-height: 52px; }
  .fields .chip:not(.tint) { background: var(--high); }
  .chip:disabled { opacity: .45; }
  .danger { background: var(--error); color: var(--on-error); }
</style>
