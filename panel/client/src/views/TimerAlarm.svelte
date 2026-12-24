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
  // Behind a room, and until Home answers after it, the buttons keep their places and take no press. A timer
  // counts on, for its end was sent. Nothing rings from an old reading: someone may have stopped it.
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
  const waits = (slot: TimerSlot, op: TimerOp) => felt?.slot === slot && felt.op === op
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
    // Where the sound is on, as in the kitchen, the bell is here before the ring. A ring brings the rest: the sound's button and what Stop sends.
    $effect(() => {
      if (acts && (firstRing || $live.cards?.includes('chime') || storage()?.getItem('panel.timer-chime.v1') === 'on')) {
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
        const late = made.hold(slot, op, false)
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

{#snippet button(row: TimerSlotView, op: TimerOp, own: SlotControls | undefined, text: string, busy: boolean, name?: string)}
  {@const { slot } = row}
  <button type="button" class="{op === 'stop' ? 'kt-ring' : 'kt-button'}" class:kt-busy={busy || waits(slot, op) || (op === 'cancel' && own?.armed)}
    data-op={op} data-testid="timer{slot}-tile-{op}" aria-label={name} aria-busy={busy} disabled={epoch === undefined || (own && !own.act[op])}
    onpointerdown={event => press(event, hold(slot, op))} onpointermove={move} onpointercancel={cancel} onblur={cancel}
    onkeydown={event => keyPress(event, hold(slot, op))} onclick={event => invoke(event, () => hold(slot, op)())}>
    {#if op === 'stop'}{@render rung(row, text)}{:else if text}{text}{:else}<Icon name="close" />{/if}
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
        {#if row.status === 'ringing' && !$homeHeld}
          {#if import.meta.env.VITE_PANEL_CONTROLS === '1' && acts}
            {@render button(row, 'stop', own, own?.sending || waits(slot, 'stop') ? 'Stopping…' : note, !!own?.sending, `Stop ${row.name}`)}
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
              {#if note}<span>{own?.armed && !lone ? 'Tap once more' : note}</span>{:else}<span>{facts.total}{facts.total && facts.note && '\u00a0·\u00a0'}</span><span>{facts.note}</span>{/if}
            </span>
          </span>
          <span class="kt-digits">{row.status === 'ringing' ? 'Was ringing' : row.value}</span>
          {#if import.meta.env.VITE_PANEL_CONTROLS === '1' && acts && (row.status === 'active' || row.status === 'paused')}
            {@const ending = own?.sending === 'cancel'}
            {@render button(row, 'add', own, `+${own?.adding || 1} min`, !!own?.adding, `Add 1 minute to ${row.name}`)}
            {@render button(row, 'cancel', own, ending ? 'Ending…' : own?.armed ? lone ? 'Tap again' : 'Cancel?' : lone ? 'Cancel' : '', ending, `Cancel ${row.name}`)}
          {/if}
          <span class="kt-bar"><span style:transform="scaleX({facts.share})"></span></span>
        {/if}
      </div>
    {/each}
  </div>
</div>
