<script lang="ts">
  import { onDestroy, tick } from 'svelte'
  import { cardEpoch, cardRequest, link } from '../core/card-actions.ts'
  import { sheetKeys } from '../core/first-read.ts'
  import { createHealthActions } from '../core/health-actions.ts'
  import {
    alertCount, alertHistory, checkerReport, faultText, healthBoard, muteStatus, repairOf, repairText, roundProgress, wallLabel,
    type HealthCheck, type HealthLane,
  } from '../core/health-detail.ts'
  import { failingFor, type Entry } from '../core/view-model.ts'
  import Facts from './Facts.svelte'
  import FirstRead from './FirstRead.svelte'
  import Icon from '../shell/Icon.svelte'

  // Only the shared clock and reported readings drive this board.
  let { entries, now }: { entries: readonly Entry[]; now: number } = $props()

  // The overall status only repeats the worst of the checks below it.
  const rows = $derived(entries.some(({ kind, state }) => kind === 'checker' && state) ? entries.filter(({ kind }) => kind !== 'appdaemon') : entries)
  const board = $derived(healthBoard(rows, now))
  const beat = $derived(board.heartbeat)
  const alerts = $derived(alertHistory(entries))
  let historyOpen = $state(false)
  // The one check opened to its full text. A key that is no longer reported opens nothing.
  let opened = $state.raw<string | null>(null)
  // Status changes also change row keys. Only the fixed public label follows a
  // checker across lanes. Never retain the opened report across a diff or outage.
  let selected = $state.raw<string | null>(null)
  const current = $derived(entries.find(entry =>
    (entry.kind === 'checker' || entry.kind === 'dependency') && entry.label === selected))
  const report = $derived(current && checkerReport(current))
  const mute = $derived(current && muteStatus(current, now))
  const paging = $derived((current?.healthReport as { muted?: unknown } | undefined)?.muted)
  const repair = $derived(current && repairOf(current))
  /** The controller counts from the start of an outage, so on a failing check these can start a repair at once. */
  function auto(on: boolean, delay: number) {
    if (current && repair) void actions?.press({
      op: 'auto', checker: current.label, on, delay, asked: current.state !== 'ok' && on && (!repair.auto || delay < repair.delay),
    })
  }
  const pending = $derived(entries.filter((entry) => repairOf(entry)?.status === 'pending'))
  // A new delay is only a draft until Save, and only for the check and the delay it was set on.
  let draft = $state.raw<{ label: string; was: number; delay: number } | null>(null)
  const delay = $derived(!repair ? 0 : draft?.label === selected && draft.was === repair.delay ? draft.delay : repair.delay)
  /** Every delay on offer, and the one that is set even if it lies between two of them. */
  const delays = $derived(!repair ? [] : Array.from({ length: Math.floor((repair.max - repair.min) / repair.step) + 1 }, (_, at) => repair.min + at * repair.step)
    .concat(repair.delay).sort((a, b) => a - b).filter((minutes, at, list) => minutes !== list[at - 1]))
  const near = $derived([delays[delays.indexOf(delay) - 1], delays[delays.indexOf(delay) + 1]])
  function put(next: number | undefined) {
    if (selected && repair && next) draft = { label: selected, was: repair.delay, delay: next }
  }
  let back = $state.raw<globalThis.HTMLButtonElement>()
  let ledger = $state.raw<globalThis.HTMLDivElement>()

  const keys = import.meta.env.VITE_PANEL_CONTROLS === '1' ? sheetKeys(link) : undefined
  const actions = import.meta.env.VITE_PANEL_CONTROLS === '1' && keys ? createHealthActions({
    keys, current: cardEpoch, request: (epoch, body) => cardRequest<unknown>('health', epoch, { ...body }),
  }) : null
  const panel = actions?.view
  const busy = $derived(!!$panel?.sending)
  const round = $derived($panel?.asked ? roundProgress(entries, $panel.asked, now) : null)
  /** What Repair would do here. Empty where it is not offered. */
  const cure = $derived(current && repair ? $panel?.repairs[current.label] ?? '' : '')
  if (actions) onDestroy(actions.destroy)

  /** The signs Home has a shape for. The others come with this sheet. */
  const SIGNS: Record<string, string> = {
    ok: 'check', success: 'check', critical: 'alert', warning: 'alert', degraded: 'alert', unknown: 'access-unknown',
    pending: 'countdown', unmuted: 'notifications',
  }
  const signOf = (entry: Entry) => (entry.healthReport as { icon?: string } | undefined)?.icon
  const KINDS = [['dependency', 'Dependencies'], ['checker', 'Checkers'], ['', 'Other readings']]
  /** The healthy checks in the groups of the house's own page. The rest stay together, worst first. */
  function groups(lane: HealthLane): [title: string, checks: HealthCheck[]][] {
    if (lane.rank !== 'ok') return [[lane.title, lane.checks]]
    return KINDS.map(([kind, title]): [string, HealthCheck[]] => [title, lane.checks.filter(({ entry }) =>
      kind ? entry.kind === kind : entry.kind !== 'dependency' && entry.kind !== 'checker')]).filter(([, checks]) => checks.length)
  }

  async function show(label: string) {
    actions?.leave()
    selected = label
    await tick()
    back?.focus()
  }

  async function close() {
    actions?.leave()
    const label = selected
    selected = null
    await tick()
    if (!ledger) return
    const button = Array.from(ledger.querySelectorAll('button')).find(item => item.value === label)
    const target = button ?? ledger
    target.focus()
  }
</script>

{#snippet sign(kind: string)}
  <span class="sign" data-sign={kind}><Icon name={SIGNS[kind] ?? `sign-${kind}`} /></span>
{/snippet}

{#snippet note()}
  {#if import.meta.env.VITE_PANEL_CONTROLS === '1' && $panel?.note}<p class="note" role="status" data-testid="health-note">{$panel.note}</p>{/if}
{/snippet}

<div class="board" data-testid="health-detail" data-state={board.worst ?? 'empty'}>
  {#if board.total === 0 && !selected}
    <p class="card muted none">This is no longer reported.</p>
  {:else}
    {#if import.meta.env.VITE_PANEL_CONTROLS === '1' && actions}
      {#key $keys}
        {#if $keys && !$panel?.ready}<FirstRead what="health buttons" read={actions.open} back={$keys.back} />{/if}
      {/key}
    {/if}
    <section class="pulse card" data-rank={beat?.rank ?? 'none'} aria-label="Heartbeat">
      <span class="mark"><Icon name="health" /></span>
      {#if beat}
        <article class="beat" data-testid="detail-{beat.entry.key}" data-tone={beat.reading.tone}>
          <div>
            <h2>{beat.entry.label}</h2>
            <!-- One line for both, so that the card keeps its height. -->
            {#if round}
              <p class="stamp" role="status" data-testid="health-round">{round[0] < round[1] ? `${round[0]} of` : 'All'} {round[1]} checked again</p>
            {:else if beat.reading.detail}
              <p class="stamp">{beat.reading.detail}</p>
            {/if}
            <Facts rows={beat.rows} />
          </div>
          <div class="timing">
            <span class="word">{beat.word}</span>
            <span class="age">{beat.reading.value}</span>
          </div>
          {@render note()}
        </article>
      {:else}
        <div class="beat">
          <p>No heartbeat reported</p>
          {@render note()}
        </div>
      {/if}
      {#if board.tally.length > 0}
        <div class="tally">
          {#each board.tally as item (item.rank)}
            <p class="count" data-rank={item.rank}><span class="n">{item.count}</span><span>{item.words}</span></p>
          {/each}
        </div>
      {/if}
      <div class="buttons">
        {#if import.meta.env.VITE_PANEL_CONTROLS === '1' && $panel?.ready}
          <button type="button" class="chip tint" data-testid="health-recheck" disabled={busy} aria-busy={$panel.sending?.op === 'recheck'}
            onclick={() => void actions?.press({ op: 'recheck' })}>{$panel.sending?.op === 'recheck' ? 'Checking…' : 'Force Re-check'}</button>
        {/if}
        {#if !selected && (alerts.length || historyOpen)}
          <button type="button" class="chip tint" aria-expanded={historyOpen} onclick={() => { actions?.leave(); historyOpen = !historyOpen }}>
            {historyOpen ? 'Back to checks' : 'Alert history'}
          </button>
        {/if}
      </div>
    </section>
    {#if pending.length}
      <!-- On every page of the sheet, so that a repair on its way can always be stopped. -->
      <section class="card stack pending" data-testid="health-pending" aria-label="Pending repairs">
        {#each pending as entry (entry.label)}
          {@const state = repairOf(entry)}
          <div class="row">
            {@render sign('pending')}
            <p class="grow">{entry.label} · {state && repairText(state, now)}</p>
            {#if import.meta.env.VITE_PANEL_CONTROLS === '1' && $panel?.repairs[entry.label]}
              <button type="button" class="chip fail" data-testid="health-cancel" disabled={busy} aria-busy={$panel.sending?.op === 'cancel' && $panel.sending.checker === entry.label}
                onclick={() => void actions?.press({ op: 'cancel', checker: entry.label })}>Cancel</button>
            {/if}
          </div>
        {/each}
      </section>
    {/if}
    {#if historyOpen}
      <!-- svelte-ignore a11y_no_noninteractive_tabindex -->
      <section class="stack scroll" data-testid="health-history" aria-label="Alert history" tabindex="0">
        <div class="row">
          <h2 class="grow">Recent alert history</h2>
          {#if alertCount(entries) > alerts.length}<p class="stamp">Latest {alerts.length} of {alertCount(entries)}</p>{/if}
          {#if import.meta.env.VITE_PANEL_CONTROLS === '1' && $panel?.ready && alerts.length}
            <button type="button" class="chip" class:fail={$panel.armed?.op === 'clear'} data-testid="health-clear" disabled={busy} aria-busy={$panel.sending?.op === 'clear'}
              onclick={() => void actions?.press({ op: 'clear' })}>{$panel.sending?.op === 'clear' ? 'Clearing…' : $panel.armed?.op === 'clear' ? 'Tap again to clear' : 'Clear Alert History'}</button>
          {/if}
        </div>
        {#if alerts.length}
          <div class="card past" role="table" aria-label="Latest 20 reported changes">
            <div role="row" class="muted">
              <span role="columnheader">When</span>
              <span role="columnheader">Checker</span>
              <span role="columnheader">Check</span>
              <span role="columnheader">Change</span>
            </div>
            {#each alerts as alert, index (index)}
              <div role="row">
                <span role="cell" class="stamp">{wallLabel(alert.time, now)}</span>
                <span role="rowheader">{alert.label}</span>
                <span role="cell">{alert.name}</span>
                <span role="cell" class="told">{@render sign(alert.sign)}{alert.words}</span>
              </div>
            {/each}
          </div>
        {:else}
          <p class="card muted">No recent changes available.</p>
        {/if}
      </section>
    {:else if selected}
      <section class="stack scroll" data-testid="health-results" aria-label={selected}>
        <div class="row">
          <button type="button" class="chip" bind:this={back} onclick={close}>
            <Icon name="back" />Back to checks
          </button>
          <div class="grow">
            <h2>{selected}</h2>
            {#if report?.checked}<p class="stamp">Last checked {wallLabel(report.checked, now)}</p>{/if}
          </div>
          {#if report?.total}<p>{report.passing} of {report.total} passing</p>{/if}
          <span class="status" data-status={current?.state}>{current?.state === 'ok' ? 'OK' : current?.state ?? 'Unavailable'}{#if current}{@const time = failingFor(current, now)}{time && ` for ${time}`}{/if}</span>
        </div>
        {#if mute || (paging === false && $panel?.ready)}
          <div class="card row" role="group" aria-label="Paging">
            <p class="grow">{mute ?? 'Paging is on. A failure alerts your phones.'}</p>
            {#if import.meta.env.VITE_PANEL_CONTROLS === '1' && $panel?.ready && current}
              {@const checker = current.label}
              {#if mute}
                <button type="button" class="chip tint" data-testid="health-unmute" disabled={busy} aria-busy={busy}
                  onclick={() => void actions?.press({ op: 'unmute', checker })}>Unmute</button>
              {:else}
                {#each [[1, 'Mute 1d'], [7, 'Mute 7d'], [0, 'Mute']] as const as [days, name] (days)}
                  <button type="button" class="chip" data-testid="health-mute-{days}" disabled={busy}
                    aria-busy={$panel.sending?.op === 'mute' && $panel.sending.days === days}
                    onclick={() => void actions?.press({ op: 'mute', checker, days })}>{name}</button>
                {/each}
              {/if}
            {/if}
          </div>
        {/if}
        {#if repair && current}
          {@const checker = current.label}
          {@const asked = $panel?.armed}
          {@const armed = asked?.op === 'repair' && asked.checker === checker}
          {@const warned = asked?.op === 'auto' && asked.checker === checker && current.state !== 'ok' ? asked : null}
          <div class="card row" role="group" aria-label="Repair" data-testid="health-repair-row">
            <div class="grow">
              {#if import.meta.env.VITE_PANEL_CONTROLS === '1' && warned}
                <!-- In place of the other lines: below them it ends under the fold at 720p. -->
                <p class="warned" role="alert" data-testid="health-warned">This check is not OK now, so the next one can {cure} at once: no countdown, no Cancel.</p>
              {:else}
                <p class="told">
                  {#if repair.status !== 'idle'}{@render sign(repair.status)}{/if}
                  <!-- A failed group names each device below. -->
                  {repairText(repair.status === 'failed' && repair.devices.length ? { ...repair, says: '' } : repair, now) || `Auto-repair ${repair.auto ? `starts ${repair.delay} min after a failure` : 'is off'}`}
                </p>
                {#each repair.devices as device (device.name)}
                  <p class="told">{@render sign(device.status)}{device.name}<span class="stamp">{device.says || device.status.replace('_', ' ')}</span></p>
                {/each}
                {#if repair.tried}<p class="stamp">Last repair {wallLabel(repair.tried, now)}</p>{/if}
              {/if}
            </div>
            {#if import.meta.env.VITE_PANEL_CONTROLS === '1' && cure}
              {@const turning = warned && !repair.auto && warned.delay === delay}
              <button type="button" class="chip" class:tint={repair.auto} class:fail={turning} data-testid="health-auto" aria-pressed={repair.auto} disabled={busy}
                onclick={() => auto(!repair.auto, delay)}>{turning ? 'Tap again to turn on' : `Auto-repair ${repair.auto ? 'on' : 'off'}`}</button>
              <div class="buttons" role="group" aria-label="Auto-repair delay" data-unsaved={delay === repair.delay ? undefined : ''}>
                <button type="button" class="chip icon" aria-label="Shorter delay" disabled={busy || !near[0]} onclick={() => put(near[0])}>−</button>
                <select class="chip minutes" data-testid="health-delay" aria-label="Minutes" value={delay} disabled={busy}
                  onchange={(event) => put(Number(event.currentTarget.value))}>
                  {#each delays as minutes (minutes)}<option value={minutes}>{minutes} min</option>{/each}
                </select>
                <button type="button" class="chip icon" aria-label="Longer delay" disabled={busy || !near[1]} onclick={() => put(near[1])}>+</button>
                {#if delay !== repair.delay}
                  {@const saving = repair.auto && warned?.delay === delay}
                  <button type="button" class="chip" class:tint={!saving} class:fail={saving} data-testid="health-delay-save" disabled={busy}
                    onclick={() => auto(repair.auto, delay)}>{saving ? 'Tap again to save' : 'Save'}</button>
                {/if}
              </div>
              {#if repair.status !== 'pending' && repair.status !== 'in_progress'}
                <button type="button" class="chip" class:fail={armed} data-testid="health-repair" disabled={busy} aria-busy={$panel?.sending?.op === 'repair'}
                  onclick={() => void actions?.press({ op: 'repair', checker, last: repair.last })}>{$panel?.sending?.op === 'repair' ? 'Starting…' : armed ? `Tap again to ${cure}` : 'Repair'}</button>
              {/if}
            {/if}
          </div>
        {/if}
        {#if report?.results.length}
          <div class="card" role="table" aria-label={selected}>
            <div role="row" class="muted">
              <span role="columnheader">Check</span>
              <span role="columnheader">Status</span>
              <span role="columnheader">Reading</span>
              <span role="columnheader">Changed</span>
            </div>
            {#each report.results as result, index (index)}
              <div role="row">
                <span role="rowheader">{result.name}</span>
                <span role="cell" class="status" data-status={result.state}>{result.state === 'ok' ? 'OK' : result.state ?? 'Unknown'}</span>
                <span role="cell">{result.value && result.value !== result.state ? result.value : '—'}</span>
                <span role="cell" class="stamp">{wallLabel(result.changed, now) || '—'}</span>
              </div>
            {/each}
          </div>
          {#if report.clipped || (report.total && report.total > report.results.length)}
            <p class="muted">Showing {report.results.length} individual results.</p>
          {/if}
        {:else}
          <p class="card muted">{current?.state || report ? 'No individual results reported.' : 'Current results are unavailable.'}</p>
        {/if}
      </section>
    {/if}
    <!-- The lanes scroll when they are long, so the keyboard has to be able to reach them. -->
    <!-- svelte-ignore a11y_no_noninteractive_tabindex -->
    <div class="ledger scroll" bind:this={ledger} class:concealed={!!selected || historyOpen} role="region" aria-label="Reported checks" tabindex="0">
      {#each board.lanes as lane (lane.rank)}
        <section class="lane" data-testid="health-lane-{lane.rank}" data-rank={lane.rank}>
          {#each groups(lane) as [title, checks] (title)}
            <h2 class="lanehead">{title}</h2>
            <div class="checks">
              {#each checks as check (check.entry.key)}
                {@const { entry, reading, rank } = check}
                {@const tile = entry.kind === 'checker' || entry.kind === 'dependency'}
                {@const report = checkerReport(entry)}
                {@const muted = muteStatus(entry, now)}
                {@const open = opened === entry.key}
                <article class="check" class:tile class:closed={!tile && check.long && !open} data-testid="detail-{entry.key}"
                  data-tone={reading.tone} data-rank={rank} data-status={entry.state}>
                  {#if tile}
                    {@const repair = repairOf(entry)}
                    {@const failed = repair?.status === 'failed'}
                    <span class="tick" role="img" aria-label={failed ? 'Repair failed' : check.word}>{#if signOf(entry) && !failed}<Icon path={signOf(entry)} />{:else}<Icon name={failed ? 'sign-failed'
                      : rank === 'ok' ? 'check' : rank === 'fault' ? 'alert' : 'access-unknown'} />{/if}</span>
                    <button class="drill" type="button" value={entry.label} onclick={() => show(entry.label)}>{entry.label}</button>
                    <span class="stamp">{failingFor(entry, now) || (rank !== 'ok' ? '' : muted ? 'Muted' : report?.total ? `${report.passing}/${report.total}` : '')}</span>
                    <Icon name="next" />
                    {#if repair && (repair.status === 'in_progress' || failed)}<p class="why">{repairText(repair, now)}</p>{/if}
                    {#if rank !== 'ok'}
                      <p class="why"><span class="word">{reading.value}</span> {faultText(report)}</p>
                      {#if muted}<p class="why">{muted}</p>{/if}
                    {/if}
                  {:else}
                    <h2>{entry.label}</h2>
                    <p class="value" class:wordy={check.wordy}>{reading.value}</p>
                    {#if reading.title !== entry.label}<p class="clip">{reading.title}</p>{/if}
                    {#if reading.detail}<p class="more clip">{reading.detail}</p>{/if}
                    <Facts rows={check.rows} />
                    {#if check.long}
                      <button type="button" class="chip toggle" aria-expanded={open} onclick={() => (opened = open ? null : entry.key)}>
                        {open ? 'Show less' : 'Show all'}
                      </button>
                    {/if}
                  {/if}
                </article>
              {/each}
            </div>
          {/each}
        </section>
      {:else}
        <p class="card muted">No other checks are reported.</p>
      {/each}
    </div>
  {/if}
</div>

<style>
  .board {
    --quiet: var(--muted);
    --rule: var(--line);
    display: grid;
    flex: 1;
    grid-template-rows: auto minmax(0, 1fr);
    gap: var(--gap);
    min-height: 0;
    min-width: 0;
  }

  .none {
    grid-row: 1 / -1;
    align-self: start;
  }

  .pulse {
    display: flex;
    align-items: center;
    gap: 1em;
    padding: 0.8em 1.1em;
    max-height: 30vh;
    overflow-y: auto;
    overflow-wrap: anywhere;
    touch-action: pan-y;
    font-size: clamp(16px, 1.12vw, 24px);
    line-height: 1.25;
  }

  .pulse[data-rank='ok'] {
    background: linear-gradient(105deg, color-mix(in srgb, var(--ok) 12%, var(--surface)), var(--surface));
  }

  /* A key that lies on a card has to look like one. */
  .chip:not(.tint, .fail) {
    background: var(--high);
  }

  /* As wide as the longest of their words, so that "Checking…" moves nothing beside it. */
  .pulse .chip {
    min-width: 9.3em;
  }

  .buttons {
    display: flex;
    flex: none;
    gap: 8px;
  }

  .minutes {
    appearance: none;
    border: 0;
    min-width: 5.4em;
    color: inherit;
    text-align-last: center;
    font-variant-numeric: tabular-nums;
  }

  .pending {
    gap: 8px;
  }

  .told + .told {
    margin-top: 6px;
  }

  .told {
    display: flex;
    align-items: start;
    gap: 0.5em;
  }

  .sign {
    display: grid;
    place-items: center;
    flex: none;
    width: 1.35em;
    height: 1.35em;
    color: var(--caution, var(--on-attention));
  }

  .sign:is([data-sign='in_progress'], [data-sign='note']) {
    color: var(--primary);
  }

  .sign:is([data-sign='success'], [data-sign='ok']) {
    color: var(--ok);
  }

  .sign:is([data-sign='failed'], [data-sign='critical']) {
    color: var(--critical, var(--on-error));
  }

  .sign:is([data-sign$='muted'], [data-sign='unknown'], [data-sign='idle']) {
    color: var(--quiet);
  }

  .sign :global(svg) {
    width: 100%;
    height: 100%;
  }

  /* These shapes come with this sheet, not with Home. */
  .board :global([data-icon='sign-in_progress']) { d: path('M20 7a5 5 0 0 1-7 5l-7 8a2 2 0 0 1-3-3l8-7a5 5 0 0 1 6-7l-3 3 1 3 3 1Z'); }
  .board :global([data-icon='sign-failed']) { d: path('M6 9h12a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2v-8a2 2 0 0 1 2-2ZM12 9V4M12 3h.1M7.5 12.5l3 3m0-3-3 3M13.5 12.5l3 3m0-3-3 3M9 18.5h6'); }
  .board :global([data-icon='sign-note']) { d: path('M6 9h12a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2v-8a2 2 0 0 1 2-2ZM12 9V4M12 3h.1M9 13v1m6-1v1M9 18h6'); }
  .board :global([data-icon='sign-muted']) { d: path('M3 18c5-4 0-13 9-14 9 1 4 10 9 14ZM10 21h4M3 3l18 18'); }
  .board :global([data-icon='sign-idle']) { d: path('M7 12h10'); }

  .board:has(> .pending) {
    grid-template-rows: auto auto minmax(0, 1fr);
  }

  .chip[aria-busy='true'] {
    opacity: 0.7;
  }

  .pulse[data-rank='overdue'] {
    --quiet: var(--on-error);
    --rule: var(--on-error);
    background: var(--error);
    color: var(--on-error);
  }

  .pulse[data-rank='missing'],
  .pulse[data-rank='none'] {
    --quiet: var(--on-attention);
    --rule: var(--on-attention);
    background: var(--attention);
    color: var(--on-attention);
  }

  .mark,
  .tick {
    display: grid;
    place-items: center;
    flex: none;
    border-radius: 50%;
    width: 2.7em;
    height: 2.7em;
    background: color-mix(in srgb, currentColor 12%, transparent);
  }

  .mark :global(svg) {
    width: 65%;
    height: 65%;
  }

  .pulse[data-rank='ok'] .mark,
  .pulse[data-rank='ok'] .word,
  .tick {
    color: var(--ok);
  }

  .beat {
    position: relative;
    display: flex;
    flex: 1;
    align-items: center;
    justify-content: space-between;
    gap: 1em;
  }

  /* A note stands over the heartbeat's words and takes no room, so nothing moves under a finger. */
  .note {
    position: absolute;
    inset: 0;
    display: grid;
    align-items: center;
    font-weight: 500;
  }

  .beat:has(> .note) > :not(.note) {
    visibility: hidden;
  }

  .beat h2 {
    font: 500 1.1em/1.3 var(--font);
  }

  .timing {
    text-align: end;
  }

  .word {
    display: block;
    font-weight: 500;
  }

  .stamp, .age {
    font-size: 0.83em;
    font-variant-numeric: tabular-nums;
  }

  .age,
  .stamp,
  .more,
  .board :global(dt) {
    color: var(--quiet);
  }

  .board :global(dl) {
    margin-top: 4px;
    padding-top: 12px;
    border-top: 1px solid var(--rule);
  }

  .board :global(dl:empty) {
    display: none;
  }

  .tally {
    display: flex;
    flex-wrap: wrap;
    gap: 4px 1em;
    align-items: center;
    max-width: 42%;
    padding-inline-start: 1em;
    border-left: 1px solid var(--rule);
  }

  .count {
    display: flex;
    align-items: center;
    gap: 0.5em;
    font-size: 0.88em;
  }

  .n {
    font-size: 1.95em;
    font-weight: 500;
  }

  .ledger, .lane {
    display: flex;
    flex-direction: column;
    gap: 8px;
  }

  .ledger {
    min-height: 0;
  }

  .lane {
    flex: none;
  }

  .lane:only-child[data-rank='ok'] {
    flex-grow: 1;
  }

  .lanehead {
    font: var(--label);
  }

  .checks {
    display: grid;
    grid-template-columns: repeat(4, minmax(0, 1fr));
    gap: clamp(4px, 0.7vh, 9px) var(--gap);
  }

  /* The checks that ask for something get wider tiles, with room for their reasons. */
  .lane:not([data-rank='ok']) > .checks {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }

  .check {
    position: relative;
    display: flex;
    flex-direction: column;
    gap: 6px;
    min-width: 0;
    padding: 14px 20px;
    border-radius: var(--inner);
    background: var(--surface);
    overflow-wrap: anywhere;
  }

  .tile {
    display: grid;
    grid-template-columns: auto minmax(0, 1fr) auto auto;
    align-content: start;
    align-items: center;
    gap: 0 0.5em;
    padding: 0.35em 0.75em;
    font-size: clamp(16px, 1.08vw, 23px);
    line-height: 1.25;
  }

  .tile > :global(svg) {
    width: 1em;
    height: 1em;
    color: var(--quiet);
  }

  .why {
    grid-column: 2 / -1;
    font-size: 0.88em;
    padding-bottom: 0.3em;
    /* A long reading ends here. The page of its check has all of it. */
    display: -webkit-box;
    -webkit-box-orient: vertical;
    -webkit-line-clamp: 3;
    line-clamp: 3;
    overflow: hidden;
  }

  .why .word {
    display: inline;
  }

  .tick {
    width: 1.4em;
    height: 1.4em;
  }

  .tick :global(svg) {
    width: 78%;
    height: 78%;
    stroke-width: 2.5;
  }

  .check[data-rank='fault'] {
    --quiet: var(--on-attention);
    --rule: var(--on-attention);
    background: var(--attention);
    color: var(--on-attention);
  }

  .check[data-rank='fault']:is([data-status='critical'], :not(.tile)) {
    --quiet: var(--on-error);
    --rule: var(--on-error);
    background: var(--error);
    color: var(--on-error);
  }

  .check[data-rank='fault'] .tick {
    color: inherit;
  }

  /* No reading: a dashed edge and slanted words, so it is not told by color alone. */
  .check[data-rank='missing'] {
    outline: 2px dashed var(--muted);
    outline-offset: -2px;
  }

  .check[data-rank='missing'] > :is(.value, .why) {
    color: var(--muted);
    font-style: italic;
  }

  .check > h2 {
    font: var(--label);
    letter-spacing: 0;
  }

  .drill {
    justify-content: start;
    text-align: start;
    font: 450 1em/1.25 var(--font);
    min-height: clamp(44px, 5vh, 56px);
  }

  .drill::after {
    content: '';
    position: absolute;
    inset: 0;
    border-radius: inherit;
  }

  /* The whole tile opens, so the whole tile lights up. */
  .drill:active:enabled {
    transform: none;
    box-shadow: none;
  }

  .drill:active::after {
    background: color-mix(in srgb, currentColor 18%, transparent);
  }

  .value {
    font: var(--value);
    letter-spacing: -1px;
  }

  .value.wordy {
    font: var(--body);
    letter-spacing: 0;
  }

  .closed :global(dd),
  .closed .clip,
  .closed > .wordy {
    display: -webkit-box;
    -webkit-box-orient: vertical;
    -webkit-line-clamp: 2;
    line-clamp: 2;
    overflow: hidden;
  }

  .ledger.concealed {
    display: none;
  }

  .row {
    flex-wrap: wrap;
  }

  /* With a countdown over it the page still shows the first results at 720p. */
  .pending,
  .card.row {
    padding-block: 8px;
  }

  /* A page scrolls. None of its rows gives up height, or its buttons are cut. */
  .stack.scroll > * {
    flex: none;
  }

  [role='row'] {
    display: grid;
    grid-template-columns: 3fr 2fr 3fr 3fr;
    align-items: center;
    gap: var(--gap);
    padding: 0.55em 0;
    overflow-wrap: anywhere;
  }

  /* A note is a sentence or two. A change is three words. */
  .past [role='row'] {
    grid-template-columns: 3fr 3fr 4fr 8fr;
  }

  [role='row'] + div {
    border-top: 1px solid var(--rule);
  }

  .status {
    justify-self: start;
    border-radius: var(--pill);
    padding: 0.2em 0.6em;
    color: var(--quiet);
  }

  /* The first letter only: "Critical for 12m". */
  .status::first-letter {
    text-transform: uppercase;
  }

  .status[data-status='ok'] {
    padding-inline: 0;
    color: var(--ok);
  }

  .status:is([data-status='warning'], [data-status='degraded']) {
    background: var(--attention);
    color: var(--on-attention);
  }

  .status[data-status='critical'] {
    background: var(--error);
    color: var(--on-error);
  }

  .toggle {
    align-self: flex-start;
    margin-top: 6px;
    color: var(--ink);
  }
</style>
