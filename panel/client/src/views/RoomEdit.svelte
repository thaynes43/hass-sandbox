<script lang="ts">
  import { onMount, tick, untrack } from 'svelte'
  import {
    moveRoomEntry,
    moveRoomSection,
    resolveRoomPreference,
    roomSections,
    toggleRoomEntry,
    toggleRoomSummary,
    type RoomPreference,
    type RoomSection,
  } from '../core/room-order.ts'

  let { room, label, sections, preference, onsave, oncancel }: {
    room: string
    label: string
    sections: readonly RoomSection[]
    preference: RoomPreference
    onsave: (preference: RoomPreference, reset: boolean) => void
    oncancel: () => void
  } = $props()

  // A private draft: cancel, navigation and closing the room never write a preference.
  // The parent keys the editor to its room and owns saving, Escape and focus return.
  let draft = $state.raw<RoomPreference>(untrack(() => resolveRoomPreference(room, sections, preference)))
  let reset = $state(false)
  let announcement = $state('')
  let title: globalThis.HTMLHeadingElement
  const current = $derived(resolveRoomPreference(room, sections, reset ? null : draft))
  const ordered = $derived(roomSections(sections, current, true))
  const hidden = $derived(new Set(current.hidden))
  const muted = $derived(new Set(current.muted ?? []))
  const total = $derived(current.order.length)
  const visible = $derived(total - current.hidden.length)

  onMount(() => title.focus())

  async function restoreMoveFocus(button: globalThis.HTMLButtonElement) {
    // Keyed moves can detach the focused node. At an endpoint, use its other arrow.
    await tick()
    if (!button.isConnected) return
    const target = button.disabled
      ? button.parentElement?.querySelector<globalThis.HTMLButtonElement>('button:not(:disabled)')
      : button
    target?.focus()
  }

  function move(key: string, name: string, delta: -1 | 1, button: globalThis.HTMLButtonElement) {
    draft = moveRoomEntry(room, sections, current, key, delta)
    reset = false
    announcement = `${name} moved ${delta === -1 ? 'up' : 'down'}.`
    void restoreMoveFocus(button)
  }

  function moveHeading(id: string, name: string, delta: -1 | 1, button: globalThis.HTMLButtonElement) {
    draft = moveRoomSection(room, sections, current, id, delta)
    reset = false
    announcement = `${name} heading moved ${delta === -1 ? 'up' : 'down'}.`
    void restoreMoveFocus(button)
  }

  function toggle(key: string, name: string) {
    const wasHidden = hidden.has(key)
    draft = toggleRoomEntry(room, sections, current, key)
    reset = false
    announcement = `${name} ${wasHidden ? 'shown' : 'hidden'}.`
  }

  function reference() {
    reset = true
    announcement = 'Original order and visibility restored. Save to keep these changes.'
  }

  function toggleSummary(key: string, name: string) {
    const wasMuted = muted.has(key)
    draft = toggleRoomSummary(room, sections, current, key)
    reset = false
    announcement = `${name} ${wasMuted ? 'shown in' : 'hidden from'} summary.`
  }
</script>

{#snippet arrow(down = false)}
  <svg viewBox="0 0 24 24" class:down aria-hidden="true"><path d="m6 14 6-6 6 6" /></svg>
{/snippet}

<section class="room-edit" aria-labelledby="room-edit-title" data-testid="room-edit">
  <header class="edit-head">
    <div class="edit-intro">
      <span class="eyebrow">This display</span>
      <h2 id="room-edit-title" bind:this={title} tabindex="-1">Arrange {label}</h2>
      <p>Choose what appears. Move items within a heading, or move the whole heading.</p>
    </div>
    <span class="shown-count" data-testid="room-edit-count">{visible} of {total} tiles</span>
  </header>

  <div class="edit-scroll" role="region" aria-label="Room items">
    {#each ordered as section, sectionIndex (section.id)}
      <section class="edit-section" aria-label={section.label} data-edit-section={section.id}>
        <header class="section-head">
          <div class="section-title">
            <h3>{section.label}</h3>
            <span>{section.entries.filter(entry => !hidden.has(entry.key)).length} of {section.entries.length} tiles</span>
          </div>
          <div class="arrows" role="group" aria-label={`${section.label} heading order`}>
            <button type="button" aria-label={`Move ${section.label} heading up`} disabled={sectionIndex === 0} onclick={(event) => moveHeading(section.id, section.label, -1, event.currentTarget)}>
              {@render arrow()}
            </button>
            <button type="button" aria-label={`Move ${section.label} heading down`} disabled={sectionIndex === ordered.length - 1} onclick={(event) => moveHeading(section.id, section.label, 1, event.currentTarget)}>
              {@render arrow(true)}
            </button>
          </div>
        </header>
        <ol>
          {#each section.entries as entry, index (entry.key)}
            {@const isHidden = hidden.has(entry.key)}
            <li class:hidden={isHidden} data-edit-entry={entry.key}>
              <span class="entry-label">{entry.label}</span>
              {#if section.summaryKeys?.includes(entry.key)}
                <button
                  type="button"
                  class="visibility"
                  class:visible={!muted.has(entry.key)}
                  aria-label={`${muted.has(entry.key) ? 'Show' : 'Hide'} ${entry.label} in summary`}
                  aria-pressed={!muted.has(entry.key)}
                  data-testid={`room-edit-summary-${entry.key}`}
                  onclick={() => toggleSummary(entry.key, entry.label)}
                >
                  <span class="visibility-dot" aria-hidden="true"></span>
                  Summary
                </button>
              {/if}
              <button
                type="button"
                class="visibility"
                class:visible={!isHidden}
                aria-label={`${isHidden ? 'Show' : 'Hide'} ${entry.label}${section.id === 'readings' ? ' tile' : ''}`}
                aria-pressed={!isHidden}
                data-testid={`room-edit-visibility-${entry.key}`}
                onclick={() => toggle(entry.key, entry.label)}
              >
                <span class="visibility-dot" aria-hidden="true"></span>
                {section.id === 'readings' ? 'Tile' : isHidden ? 'Hidden' : 'Shown'}
              </button>
              <div class="arrows" role="group" aria-label={`${entry.label} order`}>
                <button type="button" aria-label={`Move ${entry.label} up`} disabled={index === 0} onclick={(event) => move(entry.key, entry.label, -1, event.currentTarget)}>
                  {@render arrow()}
                </button>
                <button type="button" aria-label={`Move ${entry.label} down`} disabled={index === section.entries.length - 1} onclick={(event) => move(entry.key, entry.label, 1, event.currentTarget)}>
                  {@render arrow(true)}
                </button>
              </div>
            </li>
          {/each}
        </ol>
      </section>
    {:else}
      <p class="edit-empty">There are no available items to arrange in this room.</p>
    {/each}
  </div>

  <footer class="edit-footer">
    <button type="button" class="reset" data-testid="room-edit-reset" onclick={reference}>Reset to original layout</button>
    <div class="commit-actions">
      <button type="button" class="cancel" data-testid="room-edit-cancel" onclick={oncancel}>Cancel</button>
      <button type="button" class="save" data-testid="room-edit-save" onclick={() => onsave(current, reset)}>Save</button>
    </div>
  </footer>
  <span class="sr-only" role="status" aria-live="polite" aria-atomic="true">{announcement}</span>
</section>

<style>
  .room-edit {
    display: flex;
    flex: 1 1 0;
    flex-direction: column;
    min-width: 0;
    min-height: 0;
    height: 100%;
    overflow: hidden;
    color: var(--ink);
    --tap: 48px;
  }
  .edit-head { display: flex; gap: 24px; align-items: center; padding: 10px 2px 20px; }
  .edit-intro { flex: 1; min-width: 0; }
  .eyebrow { color: var(--primary); font-size: 12px; font-weight: 500; letter-spacing: 1.6px; text-transform: uppercase; }
  h2 { margin: 5px 0 7px; font-size: clamp(23px, 2vw, 32px); line-height: 1.15; }
  h2:focus { outline: none; }
  .edit-intro p { max-width: 650px; color: var(--muted); font-size: 15px; line-height: 1.45; }
  .shown-count { flex: none; padding: 10px 14px; border: 1px solid var(--line); border-radius: 30px; color: var(--muted); font-size: 14px; white-space: nowrap; }
  /* Two columns on the wall, so a name and its buttons stay close. */
  .edit-scroll { flex: 1; min-height: 0; overflow: auto; overscroll-behavior: contain; padding: 2px 2px 12px; columns: 2 600px; column-gap: 16px; scrollbar-color: var(--line) transparent; }
  .edit-section { margin-bottom: 16px; break-inside: avoid; overflow: hidden; border: 1px solid var(--line); border-radius: 16px; background: var(--surface); }
  .section-head { display: flex; align-items: center; justify-content: space-between; gap: 16px; padding: 8px 10px 8px 18px; background: var(--high); }
  .section-title { display: flex; flex: 1; align-items: baseline; gap: 12px; min-width: 0; }
  h3 { margin: 0; font-size: 17px; font-weight: 650; overflow-wrap: anywhere; }
  .section-title > span { color: var(--muted); font-size: 13px; white-space: nowrap; }
  ol { margin: 0; padding: 0; list-style: none; }
  li { display: flex; align-items: center; gap: 14px; min-height: 66px; padding: 6px 10px 6px 18px; }
  li + li { border-top: 1px solid color-mix(in srgb, var(--line) 55%, transparent); }
  .entry-label { flex: 1; min-width: 0; font-size: 16px; line-height: 1.35; overflow-wrap: anywhere; }
  .hidden .entry-label { color: var(--muted); }
  button { display: inline-flex; align-items: center; justify-content: center; border-radius: 10px; min-width: 48px; min-height: 48px; }
  button:active:enabled { transform: none; background: var(--selected); color: var(--on-selected); }
  button:disabled { opacity: 0.28; }
  .visibility { flex: none; gap: 8px; min-width: 98px; padding: 0 12px; border: 1px solid var(--line); color: var(--muted); font-size: 14px; }
  .visibility.visible { border-color: transparent; background: var(--selected); color: var(--on-selected); }
  .visibility-dot { width: 7px; height: 7px; border: 1.5px solid currentColor; border-radius: 50%; }
  .visible .visibility-dot { background: currentColor; }
  .arrows { display: flex; flex: none; gap: 4px; }
  .arrows button { background: color-mix(in srgb, var(--high) 55%, transparent); }
  svg { width: 22px; height: 22px; }
  svg.down { transform: rotate(180deg); }
  .edit-footer { display: flex; align-items: center; justify-content: space-between; gap: 18px; padding: 14px 2px 2px; border-top: 1px solid var(--line); }
  .edit-footer button { padding: 0 22px; font-size: 15px; font-weight: 550; }
  .edit-footer .reset { padding: 0 14px; color: var(--muted); }
  .commit-actions { display: flex; gap: 10px; }
  .cancel { border: 1px solid var(--line); }
  .save { min-width: 110px; background: var(--primary); color: var(--on-primary); }
  .edit-empty { padding: 30px 18px; color: var(--muted); font-size: 16px; }
  .sr-only { position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px; overflow: hidden; clip-path: inset(50%); white-space: nowrap; }
  @media (max-height: 800px) {
    .edit-head { padding-top: 0; padding-bottom: 12px; }
    .edit-intro p { font-size: 14px; }
    .edit-footer { padding-top: 10px; }
    li { min-height: 60px; padding-top: 3px; padding-bottom: 3px; }
    .section-head { padding-top: 4px; padding-bottom: 4px; }
  }
  @media (max-width: 850px) {
    .edit-head { gap: 10px; }
    .shown-count { font-size: 12px; padding: 9px; }
    li { gap: 7px; padding-left: 12px; padding-right: 7px; }
    .entry-label { font-size: 14px; }
    .visibility { min-width: 80px; padding: 0 8px; }
    .section-head { padding-left: 12px; }
    .section-title { display: block; }
    .edit-footer { gap: 8px; }
    .edit-footer button { padding: 0 15px; }
  }
</style>
