<script lang="ts">
  import { isSet, SETTINGS, settingsChanges, settingsProblem, showsAuto, type BoardAuto, type BoardRead, type Setting } from '../core/board-actions.ts'
  import { boardTime } from '../core/board-detail.ts'
  import type { Model } from '../core/protocol.ts'
  import BoardTap from './BoardTap.svelte'

  let { read, now, locked, run }: {
    read: BoardRead; now: number; locked: boolean
    run: (what: string, body: Model, seen: (read: BoardRead) => boolean | Promise<boolean>, done: string) => Promise<boolean>
  } = $props()
  // The one automation whose settings are open, as it was when they were opened. A change made
  // elsewhere since then is refused by the gateway and reported here.
  let opened = $state.raw<BoardAuto | undefined>()
  let draft = $state<Record<string, Setting>>({})
  const changes = $derived(opened ? settingsChanges(opened, draft) : {})
  const problem = $derived(settingsProblem(draft))
  const stale = $derived(!!opened && read.autos.find(row => row.auto === opened?.auto)?.rev !== opened.rev)

  function open(auto: BoardAuto | undefined) {
    opened = auto
    draft = auto ? Object.fromEntries(Object.entries(auto.settings).map(([key, value]) => [key, Array.isArray(value) ? [...value] : value])) : {}
  }
  async function save(auto: BoardAuto) {
    const set = $state.snapshot(changes) as Record<string, Setting>
    if (await run('Saving…', { op: 'settings', auto: auto.auto, rev: auto.rev, set }, isSet(auto.auto, set), auto.name + ' settings saved.')) open(undefined)
  }
  const toggle = (auto: BoardAuto) => void run(auto.on ? 'Turning off…' : 'Turning on…', { op: 'toggle', auto: auto.auto, rev: auto.rev, on: !auto.on },
    isSet(auto.auto, {}, !auto.on), auto.name + (auto.on ? ' is off.' : ' is on.'))
  const show = (auto: BoardAuto) => void run('Showing…', { op: 'show', auto: auto.auto, rev: auto.rev, board: read.board.rev },
    showsAuto(read, auto.auto), auto.name + ' is showing for 30 seconds.')
</script>

<section class="card stack" data-testid="board-automations">
  {#each read.autos as auto (auto.auto)}
    <div class="unit">
      <div class="grow">
        <h2 class="ell">{auto.name}</h2>
        <p class="muted">{auto.on ? boardTime(auto.next, now, false) && auto.next > now ? 'Next ' + boardTime(auto.next, now, false) : 'On' : 'Off'}</p>
      </div>
      <BoardTap confirm="Replace the board now?" label="Show {auto.name} for 30 seconds" disabled={locked} act={() => show(auto)}>Show 30 s</BoardTap>
      <button type="button" class="chip" aria-expanded={opened?.auto === auto.auto} aria-label="{auto.name} settings"
        onclick={() => open(opened?.auto === auto.auto ? undefined : auto)}>Settings</button>
      <BoardTap confirm={auto.on ? 'Turn off and remove?' : undefined} label="Turn {auto.on ? 'off' : 'on'} {auto.name}" main={!auto.on} disabled={locked} act={() => toggle(auto)}>{auto.on ? 'Turn off' : 'Turn on'}</BoardTap>
    </div>
    {#if opened?.auto === auto.auto}
      {@const base = opened}
      <div class="settings">
        {#each Object.entries(SETTINGS) as [key, { label, min, max, unit }] (key)}
          {@const value = draft[key]}
          {#if Array.isArray(value)}
            <div class="times" role="group" aria-label={label}>
              <p>{label}</p>
              {#each value as time, at (at)}
                <span class="time">
                  <input type="time" value={time} aria-label="Time {at + 1}" onchange={event => value[at] = event.currentTarget.value} />
                  <button type="button" class="chip" aria-label="Remove time {at + 1}" disabled={value.length < 2} onclick={() => value.splice(at, 1)}>×</button>
                </span>
              {/each}
              <button type="button" class="chip" disabled={value.length > 11} onclick={() => value.push('')}>Add a time</button>
            </div>
          {:else if typeof value === 'boolean'}
            <button type="button" class="chip" role="switch" aria-checked={value} onclick={() => draft[key] = !value}>{label}: {value ? 'Yes' : 'No'}</button>
          {:else if value !== undefined}
            <label>{label}
              <span><input type="number" inputmode="numeric" {min} {max} step="1" value={value} oninput={event => draft[key] = event.currentTarget.valueAsNumber} /> {unit}</span>
            </label>
          {/if}
        {/each}
        {#if stale}<p class="warn" role="status">These settings changed on another screen. Close and open them again.</p>
        {:else if problem}<p class="fail" role="status">{problem}</p>{/if}
        <BoardTap main disabled={locked || stale || !!problem || !Object.keys(changes).length} act={() => save(base)}>Save settings</BoardTap>
      </div>
    {/if}
  {:else}<p class="muted">No automations reported</p>{/each}
</section>

<style>
  .stack > * { flex: none; }
  .unit { flex-wrap: wrap; }
  .chip { min-height: 56px; padding: 0 18px; background: var(--high); }
  .chip[aria-checked='true'], .chip[aria-expanded='true'] { background: var(--selected); color: var(--on-selected); }
  .chip:disabled { opacity: 0.55; }
  .settings { display: flex; flex-wrap: wrap; align-items: end; gap: 14px; padding: 14px; border-radius: var(--control); background: var(--canvas); }
  .times { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; }
  .times > p, label { font: var(--detail); color: var(--muted); }
  label { display: grid; gap: 6px; }
  .time { display: flex; }
  input { width: 120px; min-height: 56px; padding: 0 12px; border: 1px solid var(--line); border-radius: var(--control); background: var(--surface); color: var(--ink); font: var(--body); }
  input[type='time'] { width: 150px; }
  .muted { font: var(--detail); }
  .warn, .fail { padding: 8px 14px; border-radius: var(--control); }
</style>
