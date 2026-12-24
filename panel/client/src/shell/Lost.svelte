<script lang="ts">
  import { onMount } from 'svelte'
  import { version } from './runtime.ts'

  // In place of a view: what happened, a second try and the way back. If its file did not come, only a new page
  // has it (version.ts). That is due by itself as soon as the server answers, and at once for "Try again".
  let { label, lost, retry, to, back, slotId }: {
    label: string
    /** The file is missing. Otherwise the view itself stopped. */
    lost: boolean
    retry?: () => void
    /** Where `back` leads. A tile on Home has no way back. */
    to?: string
    back?: () => void
    slotId?: string
  } = $props()
  onMount(() => lost ? version.fileLate() : undefined)

  // There is no sheet here that could follow the finger. A pull down still leads back.
  // A press that began before the message came is not a pull.
  let from = Infinity
</script>

<div class="card stack fail" class:lost role="alert" data-slot={slotId} data-state="faulted"
  onpointerdown={event => { from = event.clientY }} onpointerup={event => { if (event.clientY - from > 72) back?.() }}>
  <h2>{label} is unavailable</h2>
  <p>{lost ? 'It could not be loaded. The panel tries again by itself when the connection is back.' : 'This part of the panel stopped. Everything else keeps working.'}</p>
  <div class="line">
    <button type="button" class="chip" onclick={() => { if (lost) version.again(); retry?.() }}>Try again</button>
    {#if back}<button type="button" class="chip" onclick={back}>Back to {to}</button>{/if}
  </div>
</div>
