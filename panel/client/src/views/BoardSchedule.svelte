<script lang="ts">
  import { isSet, settingsChanges, settingsProblem, showsAuto, type BoardAuto, type BoardRead, type Setting } from '../core/board-actions.ts'
  import { boardTime } from '../core/board-detail.ts'
  import { ending } from '../core/opening.ts'
  import type { Model } from '../core/protocol.ts'
  import BoardFrame from './BoardFrame.svelte'
  import BoardTap from './BoardTap.svelte'

  let { read, now, locked, run }: {
    read: BoardRead; now: number; locked: boolean
    run: (what: string, body: Model, seen: (read: BoardRead) => boolean | Promise<boolean>, done: string) => Promise<boolean | undefined>
  } = $props()
  // The one automation whose settings are open, as it was when they were opened. A change made
  // elsewhere since then is refused by the gateway and reported here.
  let opened = $state.raw<BoardAuto | undefined>()
  let draft = $state.raw<Record<string, Setting>>({})
  const changes = $derived(opened ? settingsChanges(opened, draft) : {})
  // Turning it on or off gives it a new rev. Only other settings make the open ones out of date.
  const current = $derived(read.autos.find(row => row.auto === opened?.auto))
  const dirty = $derived(!!current && !!Object.keys(changes).length)
  const problem = $derived(opened && JSON.stringify(current?.settings) !== JSON.stringify(opened.settings)
    ? 'Changed on another screen. Open these again.' : opened ? settingsProblem(opened.fields, draft) : '')

  function open(auto: BoardAuto | undefined) {
    ending(1000) // the keys around the settings move
    opened = auto
    draft = auto ? { ...auto.settings } : {}
  }
  // Each change replaces the draft and the list in it, so the opened settings stay as they were.
  const change = (key: string, value: Setting) => {
    ending() // the next time stands where one was removed
    draft = { ...draft, [key]: value }
  }
  async function save(auto: BoardAuto) {
    const set = changes
    if (await run('Saving…', { op: 'settings', auto: auto.auto, rev: auto.rev, set }, isSet(auto.auto, set), auto.name + ' settings saved.'))
      // They stay open. The next automation's keys would come up under the finger.
      open(read.autos.find(row => row.auto === auto.auto))
  }
  const toggle = (auto: BoardAuto) => void run(auto.on ? 'Turning off…' : 'Turning on…', { op: 'toggle', auto: auto.auto, rev: auto.rev, on: !auto.on },
    isSet(auto.auto, {}, !auto.on), auto.name + (auto.on ? ' is off.' : ' is on.'))
  const show = (auto: BoardAuto) => void run('Showing…', { op: 'show', auto: auto.auto, rev: auto.rev, board: read.board.rev },
    showsAuto(read, auto.auto), auto.name + ' is showing for 30 seconds.')
</script>

<section class="card autos" data-testid="board-automations">
  {#each read.autos as auto (auto.auto)}
    {@const next = (auto.next ?? 0) * 1000}
    <article>
      <h2>{auto.name}</h2>
      {#if auto.frame}<BoardFrame frame={auto.frame} />{/if}
      <p class="muted">{auto.about}</p>
      <p>{auto.on ? next > now ? 'On · next ' + boardTime(next, now, false) : 'On' : 'Off'}</p>
      <div class="choices">
        {#if auto.show}<BoardTap text={auto.show} confirm="Replace the board now?" label="{auto.name}: {auto.show}" disabled={locked} act={() => show(auto)} />{/if}
        <button type="button" class="chip" aria-expanded={opened?.auto === auto.auto} aria-label="{auto.name} settings" disabled={dirty}
          onclick={() => open(opened?.auto === auto.auto ? undefined : auto)}>Settings</button>
        <BoardTap text={auto.on ? 'Turn off' : 'Turn on'} confirm={auto.on ? auto.show ? 'Turn off and remove?' : 'Turn off?' : undefined} label="Turn {auto.on ? 'off' : 'on'} {auto.name}" main={!auto.on} disabled={locked} act={() => toggle(auto)} />
      </div>
      {#if opened?.auto === auto.auto}
        <div class="settings" data-unsaved={dirty ? '' : undefined}>
          {#each opened.fields as { key, label, min, max, unit } (key)}
            {@const value = draft[key]}
            {#if Array.isArray(value)}
              <div class="choices all" role="group" aria-label={label}>
                <p>{label}</p>
                {#each value as time, at (at)}
                  <span class="time">
                    <input type="time" value={time} aria-label="Time {at + 1}" onchange={event => change(key, value.with(at, event.currentTarget.value))} />
                    <button type="button" class="chip" aria-label="Remove time {at + 1}" disabled={value.length < 2} onclick={() => change(key, value.toSpliced(at, 1))}>×</button>
                  </span>
                {/each}
                <button type="button" class="chip" disabled={value.length > 11} onclick={() => change(key, [...value, ''])}>Add a time</button>
              </div>
            {:else if typeof value === 'boolean'}
              <button type="button" class="chip all" role="switch" aria-checked={value} onclick={() => change(key, !value)}>{label}: {value ? 'Yes' : 'No'}</button>
            {:else if typeof value === 'string'}
              <label>{label}<span><input type="time" {value} onchange={event => change(key, event.currentTarget.value)} /></span></label>
            {:else if value !== undefined}
              <label>{label}
                <span><input type="number" inputmode="numeric" {min} {max} step="1" value={value} oninput={event => change(key, event.currentTarget.valueAsNumber)} /> {unit}</span>
              </label>
            {/if}
          {/each}
          <div class="choices all">
            {#if problem}<p class="fail" role="status">{problem}</p>{/if}
            <BoardTap text="Save settings" main disabled={locked || !!problem || !dirty} act={() => save(auto)} />
            <button type="button" class="chip" disabled={!dirty} onclick={() => open(undefined)}>Discard changes</button>
          </div>
        </div>
      {/if}
    </article>
  {:else}<p class="muted">No automations reported</p>{/each}
</section>

<style>
  .autos { grid-column: 1 / -1; display: grid; grid-template-columns: repeat(auto-fit, minmax(min(400px, 100%), 1fr)); align-content: start; align-items: start; }
  article { display: grid; grid-template-columns: minmax(0, 1fr) 170px; gap: 6px 14px; padding: 12px; border: 1px solid var(--line); border-radius: var(--control); }
  /* What it puts on the board, beside its words. */
  article > :global(.vb) { grid-area: 1 / 2 / span 3; align-self: start; }
  article > div { grid-column: 1 / -1; }
  .settings { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); align-items: end; gap: 10px; }
  .all { grid-column: 1 / -1; }
  label { display: grid; gap: 4px; color: var(--muted); }
  .time { display: flex; }
  .settings input[type='number'] { width: 96px; }
  .settings input[type='time'] { width: 136px; }
</style>
