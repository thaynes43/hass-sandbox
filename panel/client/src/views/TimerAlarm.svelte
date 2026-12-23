<script lang="ts">
  import { timerEpoch } from '../core/card-epoch.ts'
  import type { SlotControls, TimerControls, TimerOp } from '../core/timer-actions.ts'
  import type { Chime } from '../core/timer-chime.ts'
  import { timerFacts, timerName } from '../core/timer-facts.ts'
  import type { TimerBoard, TimerSlot, TimerSlotView } from '../core/timer-view.ts'
  import Icon from '../shell/Icon.svelte'
  import { detail, foreground, homeHeld, now, session, storage, view } from '../shell/runtime.ts'
  import { devicePress, firstTouch } from './device-press.ts'

  // The whole Timers card while a timer runs, waits or rings: one row for each, with its buttons
  // where this display may act. A tap anywhere else opens the sheet.
  let { board, count }: { board: TimerBoard; count: number } = $props()

  const live = session.state
  // A new connection needs new buttons, so a press never acts on what an old one reported.
  const epoch = $derived($live && $foreground ? timerEpoch() : undefined)
  // Behind a room, and until Home answers after it, the buttons keep their places and take no press.
  let mine = false
  const acts = $derived.by(() => {
    if (epoch === undefined) return mine && $homeHeld
    mine = !!$live.cards?.includes('timer')
    return mine
  })
  const lone = $derived(board.rows.length === 1)
  const firstRing = $derived(board.rows.find(({ status }) => status === 'ringing')?.slot)
  // A build for looking only has no buttons, so it takes none of what they need.
  const { press, move, cancel, keyPress, invoke } = import.meta.env.VITE_PANEL_CONTROLS === '1' ? devicePress() : {} as ReturnType<typeof devicePress>

  // The card only draws. What sends, waits and confirms loads with the first touch of a button.
  let controls = $state.raw<TimerControls>()
  const panel = $derived(controls?.view)
  /** The button whose press waits for that, and the timer that lost one because it could not load. */
  let felt = $state.raw<{ slot: TimerSlot; op: TimerOp }>()
  let lost = $state.raw<TimerSlot>()
  const code = import.meta.env.VITE_PANEL_CONTROLS === '1' ? firstTouch(() => import('../core/timer-send.ts'),
    state => lost = state === 'failed' ? felt?.slot : undefined) : undefined
  let chime = $state.raw<Chime>()
  const sound = $derived(chime?.status)
  const muted = $derived($sound === 'off' || $sound === 'blocked')
  let slots: readonly TimerSlotView[] = []
  if (import.meta.env.VITE_PANEL_CONTROLS === '1') {
    $effect(() => {
      slots = board.slots
      controls?.observe(slots)
    })
    $effect(() => {
      void epoch
      return () => {
        controls?.destroy()
        controls = lost = undefined
      }
    })
    // Where the sound is on, the bell is here before the ring. A ring brings the rest: the sound's button and what Stop sends.
    $effect(() => {
      if (acts && (firstRing || storage()?.getItem('panel.timer-chime.v1') === 'on')) {
        void import('../core/timer-chime.ts').then(module => chime = module.pageChime({ session, storage, view }), () => {})
      }
      if (acts && firstRing) code!.wake()
    })
  }
  /** The handle of one touch. It acts on the timer that was on screen as the finger landed, or says that it changed. */
  function hold(slot: TimerSlot, op: TimerOp) {
    code!.wake()
    const [seen, at, act] = [slots, epoch, controls?.hold(slot, op)]
    return () => {
      felt = { slot, op }
      void code!.press(({ timerControls }) => {
        if (act) return act()
        const made = controls ??= timerControls(at, slot => chime?.quiet(slot))
        made.observe(seen)
        const late = made.hold(slot, op)
        made.observe(slots)
        late()
      }, () => at === epoch).then(() => felt = undefined)
    }
  }

  function open() {
    if (!$detail) detail.set({ title: 'Timers', group: 'timers' })
  }
  const done = (name: string) => /\btimer( \d+)?$/i.test(name) ? `${timerName(name)} done` : `${name} timer done`
</script>

{#snippet button(slot: TimerSlot, op: TimerOp, name: string, text: string, own?: SlotControls, busy = false, armed = false)}
  <button type="button" class="kt-button" class:kt-busy={busy || armed || (felt?.slot === slot && felt.op === op)} data-op={op} data-testid="timer{slot}-tile-{op}" aria-label={name} aria-busy={busy}
    disabled={epoch === undefined || (own && !own.act[op])} onpointerdown={event => press(event, hold(slot, op))} onpointermove={move} onpointercancel={cancel} onblur={cancel}
    onkeydown={event => keyPress(event, hold(slot, op))} onclick={event => invoke(event, () => hold(slot, op)())}>
    {#if text}{text}{#if armed && lone}<span class="kt-wide">&nbsp;to cancel</span>{/if}{:else}<Icon name="close" />{/if}
  </button>
{/snippet}

{#snippet rung(row: TimerSlotView, note: string)}
  <Icon name="notifications" />
  <span class="kt-name">{done(row.name)}</span>
  <span class="kt-hint" role="status">{note || (!acts ? 'Ringing' : lone ? 'Tap anywhere on this card to stop' : 'Tap to stop')}</span>
  {#if lone}<span class="kt-say">or say “stop the timer”</span>{/if}
{/snippet}

<div class="card group kt" data-slot="home.timers" data-testid="group-timers" data-count={count}>
  <button type="button" class="kt-open" data-testid="timer-details" aria-label="Timers" onclick={open}></button>
  <div class="kt-rows" class:kt-lone={lone} data-testid="timer-glance" data-rows={board.rows.length}>
    {#each board.rows as row (row.slot)}
      {@const { slot } = row}
      {@const own = $panel?.slots[slot]}
      {@const note = own?.note || (lost === slot ? 'Not available' : '')}
      <div class="kt-row" class:kt-long={row.value.length > 5} data-timer={slot} data-status={row.status} data-testid="entry-{row.key}">
        {#if row.status === 'ringing'}
          {#if import.meta.env.VITE_PANEL_CONTROLS === '1' && acts}
            <button type="button" class="kt-ring" data-testid="timer{slot}-tile-stop" aria-busy={!!own?.sending} disabled={epoch === undefined || (own && !own.act.stop)}
              onpointerdown={event => press(event, hold(slot, 'stop'))} onpointermove={move} onpointercancel={cancel} onblur={cancel}
              onkeydown={event => keyPress(event, hold(slot, 'stop'))} onclick={event => invoke(event, () => hold(slot, 'stop')())}
            >{@render rung(row, own?.sending || felt?.slot === slot ? 'Stopping…' : note)}</button>
          {:else}
            <div class="kt-ring">{@render rung(row, '')}</div>
          {/if}
          {#if import.meta.env.VITE_PANEL_CONTROLS === '1' && acts && chime && muted && slot === firstRing}
            <button type="button" class="kt-sound" data-testid="alarm-sound" onclick={chime.tap}>{$sound === 'off' ? 'Turn on sound' : 'Tap for sound'}</button>
          {/if}
        {:else}
          {@const facts = timerFacts(row, $now)}
          <span class="kt-head">
            {#if lone}<span class="badge tint"><Icon name="timers" /></span>{/if}
            <span class="kt-name">{timerName(row.name)}</span>
            <span class="kt-meta" role="status">
              {#if note}<span>{own?.armed && !lone ? 'Tap once more' : note}</span>{:else}{#if facts.total}<span>{facts.total}{#if facts.note}&nbsp;·&nbsp;{/if}</span>{/if}<span>{facts.note}</span>{/if}
            </span>
          </span>
          <span class="kt-digits">{row.value}</span>
          {#if import.meta.env.VITE_PANEL_CONTROLS === '1' && acts && row.status !== 'unknown'}
            {@const ending = own?.sending === 'cancel'}
            {@render button(slot, 'add', `Add 1 minute to ${row.name}`, `+${own?.adding || 1} min`, own, !!own?.adding)}
            {@render button(slot, 'cancel', `Cancel ${row.name}`,
              ending ? 'Ending…' : own?.armed ? lone ? 'Tap again' : 'Cancel?' : lone ? 'Cancel' : '', own, ending, own?.armed)}
          {/if}
          <span class="kt-bar"><span style:transform="scaleX({facts.share})"></span></span>
        {/if}
      </div>
    {/each}
  </div>
</div>

<style>
  /* A second is all a step of the clock needs: nothing here moves on its own except a ringing bell. */
  .kt { position: relative; }
  .kt-open { position: absolute; inset: 0; }
  .kt-open:active:enabled { transform: none; }
  .kt-open:active + .kt-rows { opacity: 0.7; }
  .kt-rows {
    position: relative;
    display: grid;
    flex: 1;
    grid-auto-rows: minmax(0, 1fr);
    gap: clamp(3px, 0.6vh, 6px);
    min-height: 0;
    margin: calc(-0.6 * var(--pad));
    pointer-events: none;
    --digits: min(2.6vw, 4.65vh);
  }
  .kt-rows[data-rows='3'] { --digits: min(2vw, 3.5vh); }
  .kt-rows button { pointer-events: auto; }

  .kt-row {
    position: relative;
    display: grid;
    grid-template: minmax(0, 1fr) / minmax(0, 1fr) auto auto auto;
    align-items: center;
    column-gap: clamp(5px, 0.45vw, 9px);
    min-height: 0;
    padding-inline: clamp(8px, 0.65vw, 12px) clamp(4px, 0.4vw, 8px);
    overflow: hidden;
    border-radius: var(--inner);
    background: color-mix(in srgb, var(--ink) 7%, transparent);
  }
  .kt-head { display: grid; min-width: 0; }
  .kt-name {
    font-size: clamp(14px, 1.75vh, 19px);
    font-weight: 700;
    line-height: 1.25;
  }
  .kt-name, .kt-meta > span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  /* One line. Where both parts do not fit, the last one shows: when it is done matters more than how long it was. */
  .kt-meta {
    display: flex;
    flex-wrap: wrap;
    align-content: flex-end;
    height: 1.35em;
    overflow: hidden;
    color: var(--muted);
    font-size: clamp(12px, 1.2vh, 13px);
    line-height: 1.35;
  }
  .kt-digits {
    font-size: var(--digits);
    font-weight: 700;
    line-height: 1;
    font-variant-numeric: tabular-nums;
    letter-spacing: -0.04em;
    white-space: nowrap;
  }
  .kt-long { --digits: min(1.6vw, 2.8vh); }
  [data-rows='2'] > .kt-long { --digits: min(2vw, 3.5vh); }
  [data-status='paused'] > .kt-digits { opacity: 0.5; }
  [data-status='unknown'] > .kt-digits { font-size: clamp(14px, 1.75vh, 19px); font-weight: 400; letter-spacing: 0; opacity: 0.7; }

  .kt-button {
    display: grid;
    place-items: center;
    min-width: clamp(56px, 4vw, 76px);
    height: 48px;
    min-height: 0;
    max-height: calc(100% - 4px);
    padding-inline: 4px;
    border-radius: 24px;
    background: color-mix(in srgb, var(--ink) 15%, transparent);
    font-size: clamp(13px, 1.4vh, 15px);
    font-weight: 700;
    white-space: nowrap;
  }
  .kt-button[data-op='cancel'] { min-width: clamp(52px, 3.4vw, 64px); }
  .kt-button > :global(svg) { width: 22px; height: 22px; }
  .kt-button:active:enabled, .kt-busy { background: var(--primary); color: var(--on-primary); }
  .kt-button[data-op='cancel']:is(:active:enabled, .kt-busy) { background: #b91c1c; color: #fff; }
  .kt-button:disabled { opacity: 0.55; }

  .kt-bar { position: absolute; inset: auto 0 0; height: 4px; overflow: hidden; background: color-mix(in srgb, var(--ink) 12%, transparent); }
  .kt-bar > span { display: block; height: 100%; background: #f59e0b; transform-origin: 0 0; }

  /* The name has the whole width, and what a tap does stands under it. */
  .kt-ring {
    position: absolute;
    inset: 0;
    min-height: 0;
    display: grid;
    grid-template: auto auto / auto minmax(0, 1fr);
    place-content: center stretch;
    align-items: center;
    column-gap: clamp(6px, 0.6vw, 12px);
    text-align: left;
    padding-inline: clamp(8px, 0.65vw, 12px);
    border: 2px solid #fcd34d;
    border-radius: inherit;
    background: linear-gradient(160deg, #c2410c, #9a3412);
    color: #fff;
  }
  .kt-ring > :global(svg) { width: clamp(20px, 2.8vh, 30px); height: clamp(20px, 2.8vh, 30px); grid-row: 1 / 3; color: #fde68a; animation: kt-ring 1s ease-in-out infinite; }
  .kt-ring > .kt-name { font-size: clamp(15px, 2vh, 22px); }
  .kt-hint { font-size: clamp(12px, 1.4vh, 15px); font-weight: 700; line-height: 1.2; }
  .kt-rows:not(.kt-lone) > .kt-row:has(> .kt-sound) > .kt-ring { padding-right: 88px; }
  .kt-sound {
    position: absolute;
    right: 8px;
    width: 74px;
    height: 48px;
    min-height: 0;
    max-height: calc(100% - 8px);
    border-radius: 14px;
    background: #fff3;
    color: #fff;
    font-size: 13px;
    font-weight: 700;
    line-height: 1.15;
    text-align: center;
  }
  @keyframes kt-ring { 25% { transform: rotate(14deg); } 75% { transform: rotate(-14deg); } }
  @media (prefers-reduced-motion: reduce) { .kt-ring > :global(svg) { animation: none; } }

  /* One timer has the whole card: its time in the largest type, and buttons as wide as it is. */
  .kt-lone { margin: 0; --digits: min(5.4vw, 9.6vh); }
  .kt-lone > .kt-long { --digits: min(4.4vw, 7.8vh); }
  .kt-lone > .kt-row {
    grid-template: auto minmax(0, 1fr) auto auto / minmax(0, 1fr) minmax(0, 1fr);
    gap: 10px;
    padding: 0;
    overflow: visible;
    background: none;
  }
  .kt-lone .kt-head { display: flex; align-items: center; gap: 8px; grid-column: 1 / -1; }
  .kt-lone .kt-name { flex: 0 1 auto; font-size: clamp(15px, 1.8vh, 19px); }
  .kt-lone .kt-meta { flex: none; max-width: 70%; justify-content: flex-end; font-size: clamp(12px, 1.5vh, 16px); }
  .kt-lone .kt-digits { grid-column: 1 / -1; text-align: center; }
  .kt-lone .kt-bar { position: static; grid-area: 3 / 1 / 4 / -1; height: 8px; border-radius: 4px; }
  .kt-lone .kt-button { grid-row: 4; max-height: none; font-size: 16px; }
  .kt-lone .kt-ring { display: flex; flex-direction: column; justify-content: center; text-align: center; inset: calc(-1 * var(--pad)); padding: 8px; border-radius: var(--radius); gap: clamp(2px, 0.7vh, 8px); }
  .kt-lone .kt-ring > :global(svg) { width: clamp(28px, 5vh, 54px); height: clamp(28px, 5vh, 54px); }
  .kt-lone .kt-ring > .kt-name { max-width: 100%; font-size: clamp(22px, 3.7vh, 40px); }
  .kt-lone .kt-hint { font-size: clamp(13px, 1.7vh, 18px); }
  .kt-lone .kt-sound { top: 4px; right: 0; }
  .kt-say { font-size: clamp(12px, 1.4vh, 15px); opacity: 0.8; }

  @media (max-height: 850px) {
    .kt-wide { display: none; }
    /* The end time stays whole beside the buttons. */
    [data-rows='2'] { --digits: 3.75vh; }
    [data-rows] > .kt-long { --digits: 2.72vh; }
    .kt-rows:not(.kt-lone) > .kt-row:has(> .kt-sound) > .kt-ring { padding-right: 78px; }
    .kt-sound { right: 6px; width: 68px; font-size: 12px; }
    .kt-lone > .kt-row { grid-template: auto minmax(0, 1fr) auto / minmax(0, 1fr) auto auto; gap: 6px; }
    .kt-lone { --digits: min(3.9vw, 6.9vh); }
    .kt-lone > .kt-long { --digits: min(2.8vw, 5vh); }
    .kt-lone .kt-digits { grid-area: 2 / 1; text-align: left; }
    .kt-lone .kt-bar { height: 6px; }
    .kt-lone .kt-button { grid-row: 2; min-width: 60px; font-size: 14px; }
    .kt-lone .kt-button[data-op='cancel'] { min-width: 66px; }
  }
</style>
