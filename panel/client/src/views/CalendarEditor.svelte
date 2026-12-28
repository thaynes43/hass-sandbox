<script lang="ts">
  import { untrack } from 'svelte'
  import { formFor, shift, type CalendarEvent, type CalendarSource, type Form, type Page } from '../core/calendar-range.ts'
  import { devicePress } from './device-press.ts'

  // The choices, their words and every answer come from the gateway. The form goes back as it was typed.
  let { page, calendar, event, date, hour, pending, live, notice, save, back }: {
    page: Page; calendar?: CalendarSource; event?: CalendarEvent; date: string; hour?: readonly string[]
    pending: boolean; live: boolean; notice: string; save: (body: Record<string, unknown>) => Promise<void>; back: () => void
  } = $props()

  /** The step, named as in the request. An event opens with its facts. */
  let op = $state.raw(untrack(() => event ? '' : 'create'))
  let form = $state.raw(untrack(() => formFor(date, event, hour)))
  let into = $state.raw(untrack(() => [calendar?.source ?? page.into![0][0]]))
  let scope = $state.raw('one')
  /** What was chosen by a key counts as much as what was typed. */
  let unsaved = $state.raw(false)
  const change = (part: Partial<Form>) => {
    form = { ...form, ...part }
    unsaved = true
  }
  const series = $derived(op !== 'create' && event?.recurring)
  const choice = $derived(page.scopes?.find(([value]) => value === scope))
  const own = $derived(page.weekdays?.[new Date(form.start).getUTCDay()]?.[0] ?? '')
  const unit = $derived(page.repeats?.find(([value]) => value === form.repeat)?.[2])
  const body = $derived(op && (op === 'delete' || (form.title.trim() && into.length)) ? {
    op, ...(event && { source: calendar!.source, start: page.start, end: page.end, revision: event.revision }),
    ...(op !== 'create' && { scope }), ...(op === 'delete' ? { confirm: true } : { form, into }),
  } : undefined)
  const { press, move, cancel, keyPress, invoke } = devicePress()

  function action(): (() => void) | undefined {
    const selected = body
    if (!selected || !live || pending) return
    return () => {
      if (live && !pending && body === selected) void save(selected)
    }
  }

  function step(next: string): void {
    form = formFor(date, event)
    into = [calendar!.source]
    scope = 'one'
    if (next === 'create') {
      // A copy is one event, for another calendar when there is one.
      change({ repeat: '', days: [], ends: '' })
      into = (page.into!.filter(([source]) => source !== into[0])[0] ?? page.into![0]).slice(0, 1)
    }
    op = next
    unsaved = false
  }

  const toggle = (list: string[], value: string) => list.includes(value) ? list.filter(item => item !== value) : [...list, value]
</script>

{#snippet chips(label: string, items: readonly (readonly string[])[] | undefined, chosen: readonly string[], choose: (value: string) => void)}
  <div class="tools wide" role="group" aria-label={label}>
    <span class="muted">{label}</span>
    {#each items as [value, name] (value)}
      <button type="button" class="chip" class:tint={chosen.includes(value)} aria-pressed={chosen.includes(value)} disabled={pending}
        onclick={() => { unsaved = true; choose(value) }}>{name}</button>
    {/each}
  </div>
{/snippet}

<div class="editor" data-testid="calendar-editor" data-unsaved={unsaved ? '' : undefined}>
  <div class="tools">
    <button type="button" class="chip" disabled={pending} onclick={() => op && event ? step('') : back()}>
      {op ? 'Cancel' : 'Back to dates'}
    </button>
    <h2>{!op ? calendar!.label : op === 'edit' ? 'Edit event' : op === 'delete' ? 'Delete event' : event ? 'Copy event' : 'Add event'}</h2>
  </div>
  {#if op && op !== 'delete'}
    <div class="card fields">
      {#if series}
        {@render chips('Change', page.scopes, [scope], value => scope = value)}
        <p class="wide muted">{choice?.[4]}</p>
      {/if}
      {@render chips(event ? 'Calendar' : 'Calendars', page.into, into, value => into = op === 'edit' ? [value] : toggle(into, value))}
      <label class="wide">Title <input autocomplete="off" value={form.title} oninput={e => change({ title: e.currentTarget.value })} disabled={pending} /></label>
      <label>Start date <input type="date" value={form.start} oninput={e => change({ start: e.currentTarget.value, ...(form.end < e.currentTarget.value && { end: e.currentTarget.value }) })} disabled={pending} /></label>
      <label>{form.allDay ? 'Last day included' : 'End date'} <input type="date" value={form.end} oninput={e => change({ end: e.currentTarget.value })} disabled={pending} /></label>
      <button type="button" class="chip" class:tint={form.allDay} aria-pressed={form.allDay} disabled={pending}
        onclick={() => change({ allDay: !form.allDay })}>All day {form.allDay ? 'on' : 'off'}</button>
      {#if !form.allDay}
        <label>Start time · New York <input type="time" value={form.from} oninput={e => change({ from: e.currentTarget.value })} disabled={pending} /></label>
        <label>End time · New York <input type="time" value={form.to} oninput={e => change({ to: e.currentTarget.value })} disabled={pending} /></label>
      {/if}
      {#if !series || scope !== 'one'}
        {@render chips('Repeat', event?.rule === 'KEEP' && op === 'edit' ? [['KEEP', 'As now'], ...page.repeats!] : page.repeats, [form.repeat], repeat => change({ repeat }))}
        {#if unit}
          <label class="row wide">Every <input inputmode="numeric" maxlength="2" value={form.every} oninput={e => change({ every: e.currentTarget.value })} disabled={pending} /> {unit}</label>
          {#if form.repeat === 'WEEKLY'}
            {@render chips('Days', page.weekdays, [own, ...form.days], day => day !== own && change({ days: toggle(form.days, day) }))}
          {/if}
          {@render chips('Ends', page.ends, [form.ends], ends => change({ ends, limit: ends === 'until' ? shift(form.start, 28) : ends && '10' }))}
          {#if form.ends === 'until'}
            <label class="row wide">Last date <input type="date" value={form.limit} oninput={e => change({ limit: e.currentTarget.value })} disabled={pending} /></label>
          {:else if form.ends}
            <label class="row wide">After <input inputmode="numeric" maxlength="4" value={form.limit} oninput={e => change({ limit: e.currentTarget.value })} disabled={pending} /> times</label>
          {/if}
        {/if}
      {/if}
      <label>Location <textarea rows="2" value={form.location} oninput={e => change({ location: e.currentTarget.value })} disabled={pending}></textarea></label>
      <label>Notes <textarea rows="2" value={form.notes} oninput={e => change({ notes: e.currentTarget.value })} disabled={pending}></textarea></label>
    </div>
  {:else if event}
    <article class="card facts">
      <span class="muted">Event</span><h2>{event.title || 'Untitled event'}</h2>
      <span class="muted">When</span><p>{event.day && event.day + ' · '}{event.when}</p>
      {#if event.recurring}<span class="muted">Repeats</span><p>{event.repeat || 'Yes'}</p>{/if}
      {#if event.location}<span class="muted">Location</span><p class="notes">{event.location}</p>{/if}
      {#if event.notes}<span class="muted">Notes</span><p class="notes">{event.notes}</p>{/if}
    </article>
    {#if op}
      {#if series}{@render chips('Delete', page.scopes, [scope], value => scope = value)}{/if}
      <p role="alert">{series ? choice?.[2] : 'Delete this event?'} This cannot be undone.</p>
    {:else}
      <div class="tools">
        {#if event.edit}<button type="button" class="chip primary" disabled={!live} onclick={() => step('edit')}>Edit</button>{/if}
        {#if event.revision && page.into?.length}<button type="button" class="chip" disabled={!live} onclick={() => step('create')}>Copy…</button>{/if}
        {#if event.remove}<button type="button" class="chip danger" disabled={!live} onclick={() => step('delete')}>Delete…</button>{/if}
        {#if !event.revision}<p class="muted">View only</p>{/if}
      </div>
    {/if}
  {/if}
  <div class="tools commit">
    <p class:muted={!notice} role="status">{pending ? 'Checking calendar…' : !live && op ? 'Waiting for the calendar. Nothing is lost.' : !live && event?.revision ? 'Waiting for the calendar.' : notice || op === 'edit' && calendar!.replaces || ''}</p>
    {#if op}
      <button type="button" class="chip" class:danger={op === 'delete'} class:primary={op !== 'delete'}
        data-testid="calendar-submit" disabled={!live || !body || pending}
        onpointerdown={e => press(e, action())} onpointermove={move} onpointercancel={cancel} onblur={cancel}
        onkeydown={e => keyPress(e, action())} onclick={e => invoke(e, action())}>
        {op === 'delete' ? (series ? choice?.[3] : 'Confirm delete') : op === 'edit' ? 'Save changes' : 'Add event'}
      </button>
    {/if}
  </div>
</div>

<style>
  .editor {
    display: flex; flex-direction: column; gap: var(--gap); width: min(100%, 960px); margin-inline: auto;
    font: var(--body); overflow-wrap: anywhere;
  }
  .tools { display: flex; align-items: center; gap: 8px 12px; flex-wrap: wrap; }
  /* Long forms scroll. Saving, and what came of it, stay in view. */
  .commit { position: sticky; bottom: 0; padding-top: 8px; background: color-mix(in srgb, var(--canvas) 60%, var(--surface)); }
  .commit > p { flex: 1; }
  .editor .card { flex: none; min-height: auto; }
  .fields {
    display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px 20px; align-items: center;
  }
  .fields > button { grid-column: 1 / -1; justify-self: start; }
  .fields .tools > span { min-width: 5.5em; }
  .notes { white-space: pre-line; }
  .wide { grid-column: 1 / -1; }
  label { display: grid; gap: 4px; font: var(--detail); }
  .row { display: flex; align-items: center; gap: 12px; }
  .row > input { width: 5em; text-align: center; }
  .row > [type=date] { width: 10em; }
  input, textarea {
    box-sizing: border-box; width: 100%; min-width: 0; min-height: 48px; padding: 8px;
    color: inherit; background: var(--canvas); border: 1px solid var(--line); border-radius: var(--control);
    font: var(--label);
  }
  /* The fields grow with their text, and the form scrolls. */
  textarea { resize: none; field-sizing: content; }
  .chip { min-height: 52px; }
  .fields .chip:not(.tint) { background: var(--high); }
  .chip:disabled { opacity: .45; }
  .danger { background: var(--error); color: var(--on-error); }
</style>
