<script lang="ts" generics="Row extends KeyRow">
  import { tick } from 'svelte'
  import type { Key, KeyRow } from '../core/device-keys.ts'
  import { ending } from '../core/opening.ts'
  import Icon from '../shell/Icon.svelte'
  import { devicePress } from './device-press.ts'

  // The rows of keys that a device offers. Words, order, drawings and what can be pressed come finished from
  // the gateway. This draws them and says what was pressed. Whoever mounts it knows how that is sent.
  let { rows, of, asked, press: send }: {
    rows: readonly Row[]
    /** The device's own name, for the spoken name of a row. */
    of: string
    /** By `op`, or by the key where a row has none: what was asked and is not reported yet. */
    asked?: Partial<Record<string, string>>
    press(row: Row, value: string, more: Key[2]): void
  } = $props()
  const { press, move, cancel, keyPress, invoke } = devicePress()
  /** Arguments, so that it keeps what it was made with. A closure in the markup reads the row as it is when the finger lifts. */
  const hold = (row: Row, value: string, more: Key[2]) => () => send(row, value, more)
  /** The long rows that are open. Home's Music sheet has room for one. */
  let open = $state.raw<(string | undefined)[]>([])
  /** Opens a long row, or closes it, all before the next frame. The line that was tapped stays under the finger. */
  async function unfold({ currentTarget: line }: { currentTarget: globalThis.HTMLElement }, op?: string) {
    const sheet = line.closest<globalThis.HTMLElement>('.device-sheet')
    const { top, bottom } = line.getBoundingClientRect()
    const moved = () => line.getBoundingClientRect().top - top
    const others = open.filter(other => other !== op)
    open = others.length < open.length ? others : sheet ? [...others, op] : [op]
    ending() // what stands around the line moves all the same
    await tick()
    const list = line.nextElementSibling as globalThis.HTMLElement | null
    if (!sheet) {
      // It opens above the lines, which stand on the lower edge of their board, and is as high as that has room for.
      if (list) list.style.maxHeight = list.offsetHeight - moved() + 'px'
      return
    }
    const card = sheet.parentElement!, inside = sheet.firstElementChild as globalThis.HTMLElement
    if (list) {
      // Below, or above where it does not fit and more of it can be seen. The word on what became of a press stands there.
      card.style.cssText = 'height: 100%'
      const seen = sheet.getBoundingClientRect(), below = seen.bottom - bottom - 8, above = top - seen.top - 48
      const up = list.offsetHeight > below && above > below
      list.style.cssText = `order: ${up ? -1 : 0}; max-height: ${up ? above : below}px; overflow-y: auto`
    }
    // The sheet is as high up as it can be, and scrolls. By what is left it comes down, or its lower edge comes up. It is
    // still as long as its content, so it grows with a row that comes later.
    const lay = (down: number) => {
      card.style.cssText = `margin-top: calc(var(--sheet-edge) + ${down}px); max-height: calc(100% - 2 * var(--sheet-edge) - ${down}px)`
    }
    lay(0)
    inside.style.marginBottom = ''
    sheet.scrollTop += Math.ceil(moved()) // it scrolls by whole pixels
    const rest = Math.ceil(moved())
    if (rest > 0) {
      // After a scroll in a full sheet, the closed list leaves its place empty until the next time.
      inside.style.marginBottom = (list || sheet.scrollHeight === sheet.clientHeight ? -sheet.scrollTop - rest : rest) + 'px'
      sheet.scrollTop += rest
    }
    lay(-moved())
  }
</script>

{#snippet keys(row: Row)}
    <div>
      <!-- By place: when Play turns into Pause it is still the key under the finger. -->
      {#each row.all as [value, label, more], place (place)}
        {@const wanted = asked?.[row.op ?? value]}
        {@const on = more?.on ?? (row.op ? (wanted ?? row.now) === value : undefined)}
        <!-- The row that was under the finger, also when a newer reading replaces it before the click. -->
        {@const act = hold(row, value, more)}
        <button type="button" class="chip" class:tint={on} data-testid={(row.op ? row.op + '-' : '') + value}
          aria-pressed={on} aria-busy={wanted === value} disabled={more?.off}
          onpointerdown={event => press(event, act)} onpointermove={move} onpointercancel={cancel} onblur={cancel}
          onkeydown={event => keyPress(event, act)} onclick={event => invoke(event, act)}>
          {#if more?.draw}<Icon path={more.draw} />{/if}{label}{#if more?.says}<span>{more.says}</span>{/if}
        </button>
      {/each}
    </div>
{/snippet}

{#each rows as row, at (row.op ?? at)}
  {#if row.fold}
    <!-- A long list opens beside its name, which also says where the device is. -->
    <section>
      <button type="button" class="chip" aria-expanded={open.includes(row.op)} onclick={event => unfold(event, row.op)}>
        {row.name}<span class="muted">{row.all.find(([value]) => value === row.now)?.[1]}</span>
      </button>
      {#if open.includes(row.op)}{@render keys(row)}{/if}
    </section>
  {:else}
    <div class="keys" role="group" aria-label={row.name ? `${row.name} of ${of}` : of}>
      {#if row.name}<span class="muted">{row.name}</span>{/if}
      {@render keys(row)}
    </div>
  {/if}
{/each}

<style>
  .keys { display: flex; align-items: center; gap: 8px; min-width: 0; }
  .keys > span { flex: 0 0 70px; font: 400 17px/22px var(--font); }
  /* Equal keys on one line, and on as many lines as a long row needs. */
  div > div, section > div { flex: 1; display: grid; grid-template-columns: repeat(auto-fit, minmax(96px, 1fr)); gap: 8px; min-width: 0; }
  /* A long list has long names, and stands last: opened, it pushes nothing away and the note stays above it. */
  section { display: flex; flex-direction: column; gap: 8px; order: 1; }
  section > div { flex: none; grid-template-columns: repeat(auto-fit, minmax(160px, 1fr)); }
  section > button { display: flex; align-items: center; gap: 16px; width: 100%; padding-inline: 18px; text-align: left; }
  section > button::after { content: ''; flex: none; width: 9px; height: 9px; margin: -5px 4px 0 auto; border: solid; border-width: 0 2.5px 2.5px 0; rotate: 45deg; }
  section > button > span { flex: 1; text-align: right; }
  /* Its list may stand above it, right below another line. */
  [aria-expanded='true'] { box-shadow: inset 0 0 0 2px var(--primary); }
  [aria-expanded='true']::after { margin-top: 5px; rotate: 225deg; }
  button { min-width: 0; min-height: 52px; padding: 4px 6px; border-radius: 18px; font: 500 18px/1.15 var(--font); text-align: center; white-space: normal; overflow-wrap: anywhere; touch-action: pan-y; }
  button:not(.tint) { background: var(--high); }
  button[aria-busy='true'] { background: color-mix(in oklab, var(--selected) 55%, var(--high)); color: var(--ink); }
  button:disabled { opacity: .5; }
  /* What a press will do stands below the name. A key that cannot be pressed says why, so its words stay readable. */
  div > button:has(> span) { flex-direction: column; gap: 0; }
  div > button > span { font: 400 15px/1.2 var(--font); }
  div > button:disabled:has(> span) { background: none; opacity: .8; }
  button:focus-visible { outline: 3px solid var(--primary); outline-offset: 2px; }
</style>
