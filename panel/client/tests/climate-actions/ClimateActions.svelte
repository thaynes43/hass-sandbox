<script lang="ts">
  import { heldPress } from '../held-press.ts'
  import {
    BLANK_VIEW, MODES, MODE_LABELS, SETPOINTS, ZONES, createClimateActions, formatDegrees, setpointOf,
    type ClimateActions, type ClimateSession, type ZoneView, type ZonesView,
  } from './climate-actions.ts'

  // Test-mounted only (OP1221). The session is always injected, never imported.
  let { session, capabilities }: { session: ClimateSession; capabilities: readonly string[] } = $props()

  let actions: ClimateActions | null = null
  let view = $state.raw<ZonesView>(BLANK_VIEW)

  // One set of controls per session and grant. A change of either starts a fresh one.
  $effect(() => {
    const next = createClimateActions(session, capabilities)
    const stop = next.view.subscribe((value) => (view = value))
    actions = next
    return () => {
      stop()
      next.destroy()
      if (actions === next) actions = null
    }
  })
</script>

{#snippet control(zone: ZoneView, id: string, text: string, name: string | undefined, pressed: boolean | undefined)}
  <button
    use:heldPress
    type="button"
    data-testid={id}
    aria-label={name}
    aria-pressed={pressed}
    aria-busy={zone.status === 'pending' && zone.action === id ? true : undefined}
    disabled={!zone.enabled.includes(id)}
    onpointerdown={(event) => {
      if (event.isPrimary && event.button === 0) actions?.hold(id, 'pointer')
    }}
    onpointercancel={() => actions?.cancel(id, 'pointer')}
    onblur={() => actions?.cancel(id, 'space')}
    onkeydown={(event) => {
      if (event.key === 'Enter' && event.repeat) event.preventDefault()
      if (event.key !== ' ') return
      event.preventDefault()
      if (!event.repeat) actions?.hold(id, 'space')
    }}
    onkeyup={(event) => {
      if (event.key !== ' ') return
      event.preventDefault()
      actions?.press(id, 'space')
    }}
    onclick={(event) => actions?.press(id, event.detail ? 'pointer' : undefined)}
  >
    {text}
  </button>
{/snippet}

<section class="zones" data-testid="climate-actions" aria-label="Thermostats">
  {#each ZONES as number (number)}
    {@const zone = view[number]}
    {@const reading = zone.reading}
    <div class="zone" role="group" aria-label="Zone {number}">
      <p
        class="status"
        data-testid="zone{number}-status"
        data-status={zone.status}
        data-mode={reading?.mode}
        data-reason={zone.reason ?? undefined}
        data-action={zone.action ?? undefined}
        aria-live="polite"
      >
        <span class="name ell">Zone {number}</span>
        <span class="value ell" data-testid="zone{number}-current">{reading ? formatDegrees(reading.current) : ''}</span>
        <span class="label ell">{zone.label}</span>
        <span class="note ell">{zone.note}</span>
      </p>
      <div class="modes">
        {#each MODES as mode (mode)}
          {@render control(zone, `zone${number}-${mode}`, MODE_LABELS[mode], undefined, reading?.mode === mode)}
        {/each}
      </div>
      <div class="steps">
        {#each SETPOINTS as setpoint (setpoint.side)}
          {@const degrees = setpointOf(reading, setpoint.side)}
          <div class="step" hidden={degrees === null}>
            {@render control(zone, `zone${number}-${setpoint.down}`, '−', `${setpoint.label} down`, undefined)}
            <span class="setpoint">
              <span class="label ell">{setpoint.label}</span>
              <span class="degrees ell" data-testid="zone{number}-{setpoint.side}">{degrees === null ? '' : formatDegrees(degrees)}</span>
            </span>
            {@render control(zone, `zone${number}-${setpoint.up}`, '+', `${setpoint.label} up`, undefined)}
          </div>
        {/each}
      </div>
    </div>
  {/each}
</section>

<style>
  .zones {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: var(--gap);
    padding: var(--gap);
    background-color: var(--canvas);
    color: var(--ink);
  }
  .zone {
    display: grid;
    align-content: start;
    gap: var(--gap);
    padding: var(--gap);
    border: 2px solid var(--line);
    border-radius: var(--card);
    background-color: var(--surface);
  }
  .status {
    display: grid;
    grid-template-columns: minmax(0, 1fr) auto;
    align-items: baseline;
    column-gap: var(--gap);
    margin: 0;
  }
  .modes,
  .steps {
    display: grid;
    grid-auto-flow: column;
    grid-auto-columns: minmax(0, 1fr);
    gap: var(--gap);
  }
  /* Holds the row of a zone that reports no setpoint, so a mode change moves nothing below it. */
  .steps {
    min-height: var(--tap);
  }
  .step {
    display: grid;
    grid-template-columns: var(--tap) minmax(0, 1fr) var(--tap);
    align-items: center;
    gap: var(--gap);
  }
  .step[hidden] {
    display: none;
  }
  .setpoint {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
    text-align: center;
  }
  button {
    box-sizing: border-box;
    min-height: var(--tap);
    border: 2px solid var(--line);
    border-radius: var(--control);
    background-color: var(--surface);
    color: var(--ink);
    font: var(--label);
  }
  button:disabled {
    border-style: dashed;
    background-color: var(--high);
    color: var(--muted);
  }
  /* The reported mode. It takes no press, and it is still the one that reads as chosen. */
  button[aria-pressed='true'] {
    border-style: solid;
    border-color: var(--primary);
    background-color: var(--selected);
    color: var(--on-selected);
  }
  button[aria-busy='true'] {
    border-style: solid;
    border-color: var(--attention);
    background-color: var(--attention);
    color: var(--on-attention);
  }
  .ell {
    overflow: hidden;
    white-space: nowrap;
    text-overflow: ellipsis;
  }
  .name,
  .label {
    font: var(--label);
    color: var(--muted);
  }
  .value {
    font: var(--value);
    text-align: end;
  }
  .degrees {
    font: var(--title);
  }
  .note {
    font: var(--detail);
    color: var(--muted);
    text-align: end;
  }
  /* Hold their lines, so a value or note that arrives moves nothing. */
  .value:empty::before,
  .note:empty::before {
    content: '\a0';
  }
  .status[data-status='fault'] .note {
    color: var(--on-error);
    background-color: var(--error);
  }
</style>
