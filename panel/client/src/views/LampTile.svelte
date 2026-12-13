<script lang="ts">
  import { isModel } from '../core/protocol.ts'
  import { route, session } from '../shell/runtime.ts'

  let { slotId }: { slotId: string } = $props()

  const live = session.state
  const ACTION = 'lamp.set'

  // Only the model of the view on screen is shown. A snapshot for another view never is.
  const lamp = $derived.by(() => {
    if ($live.viewId !== $route.viewId) return null
    const value = $live.display?.lamp
    return isModel(value) && typeof value.on === 'boolean' ? value.on : null
  })
  const pending = $derived($live.pendingActions.includes(ACTION))
  const disabled = $derived(!$live.controlsEnabled || lamp === null || pending)

  function toggle(): void {
    if (lamp === null) return
    session.command(ACTION, { on: !lamp }, { lamp: { on: !lamp } })
  }
</script>

<button
  type="button"
  class="card switch"
  role="switch"
  aria-checked={lamp === true}
  aria-busy={pending}
  {disabled}
  data-slot={slotId}
  data-testid="lamp"
  onclick={toggle}
>
  <span class="stack">
    <span class="title">Fixture lamp</span>
    <span class="muted">
      {#if lamp === null}
        Waiting for state
      {:else if pending}
        {lamp ? 'Turning on' : 'Turning off'}
      {:else}
        {lamp ? 'On' : 'Off'}
      {/if}
    </span>
  </span>
  <span class="track"></span>
</button>
