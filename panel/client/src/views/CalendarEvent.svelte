<script lang="ts">
  import { onMount } from 'svelte'
  import Icon from '../shell/Icon.svelte'
  import { eventDetail } from '../core/agenda-week.ts'
  import type { Entry } from '../core/view-model.ts'

  // One event in place of the agenda. It reads the live entry, so a change or a removal shows here too.
  let { entry, now, back }: { entry: Entry | undefined; now: number; back: () => void } = $props()

  const event = $derived(entry ? eventDetail(entry, now) : null)
  let button: globalThis.HTMLElement | undefined = $state.raw()
  onMount(() => button?.focus({ preventScroll: true }))

  // Escape steps back to the agenda. The shell closes the whole sheet only for a key nobody took.
  function onkeydown(press: { key: string; repeat: boolean; preventDefault(): void }): void {
    if (press.key !== 'Escape' || press.repeat) return
    press.preventDefault()
    back()
  }
</script>

<div class="agenda" data-testid="calendar-event">
  <div class="line">
    <button type="button" class="chip" data-testid="event-back" bind:this={button} onclick={back} {onkeydown}>
      <Icon name="back" />Back to calendar
    </button>
  </div>
  <article class="card event">
    {#if event}
      <h2>{event.title}</h2>
      <p class="agenda-when"><span class="agenda-flag" class:quiet={event.status !== 'Now'}>{event.status}</span></p>
      <dl class="facts">
        {#each event.rows as [name, value] (name)}
          <dt class="muted">{name}</dt>
          <dd>{value}</dd>
        {/each}
      </dl>
    {:else}
      <p role="status">This event is no longer reported.</p>
    {/if}
  </article>
</div>

<style>
  .event {
    display: flex;
    flex-direction: column;
    gap: 16px;
    min-height: 0;
    overflow-y: auto;
    overflow-wrap: anywhere;
    touch-action: pan-y;
    font: var(--body);
  }

  h2 { font: var(--title); }
</style>
