<script lang="ts">
  import { BLANK_VIEW, UNITS, UNIT_LABELS, buttonsOf, createShades, type Shades, type ShadeSession, type ShadesView } from './shades.ts'

  // Test-mounted only (OP1201). The session is always injected, never imported.
  let { session, capabilities }: { session: ShadeSession; capabilities: readonly string[] } = $props()

  let shades: Shades | null = null
  let view = $state.raw<ShadesView>(BLANK_VIEW)

  // One set of controls per session and grant. A change of either starts a fresh one.
  $effect(() => {
    const next = createShades(session, capabilities)
    const stop = next.view.subscribe((value) => (view = value))
    shades = next
    return () => {
      stop()
      next.destroy()
      if (shades === next) shades = null
    }
  })
</script>

<section class="shades" data-testid="shades" aria-label="Shades">
  {#each UNITS as unit (unit)}
    {@const shade = view[unit]}
    <div class="unit" role="group" aria-label={UNIT_LABELS[unit]}>
      <p
        class="status"
        data-testid="{unit}-status"
        data-status={shade.status}
        data-state={shade.reading ?? undefined}
        data-reason={shade.reason ?? undefined}
        data-action={shade.action ?? undefined}
        aria-live="polite"
      >
        <span class="name ell">{UNIT_LABELS[unit]}</span>
        <span class="value ell">{shade.value}</span>
        <span class="note ell">{shade.note}</span>
      </p>
      <div class="buttons">
        {#each buttonsOf(unit) as button (button.id)}
          <button
            type="button"
            data-testid={button.id}
            aria-busy={shade.status === 'pending' && shade.action === button.id ? true : undefined}
            disabled={!shade.enabled.includes(button.id)}
            onclick={() => shades?.press(button.id)}
          >
            {button.label}
          </button>
        {/each}
      </div>
    </div>
  {/each}
</section>

<style>
  .shades {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: var(--gap);
    padding: var(--gap);
    background-color: var(--canvas);
    color: var(--ink);
  }
  .unit {
    display: grid;
    gap: var(--gap);
    padding: var(--gap);
    border: 2px solid var(--line);
    border-radius: var(--card);
    background-color: var(--surface);
  }
  .status {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
    margin: 0;
  }
  .buttons {
    display: grid;
    grid-auto-flow: column;
    grid-auto-columns: minmax(0, 1fr);
    gap: var(--gap);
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
  button[aria-busy='true'] {
    border-color: var(--attention);
    background-color: var(--attention);
    color: var(--on-attention);
  }
  .ell {
    overflow: hidden;
    white-space: nowrap;
    text-overflow: ellipsis;
  }
  .name {
    font: var(--label);
    color: var(--muted);
  }
  .value {
    font: var(--value);
  }
  .note {
    font: var(--detail);
    color: var(--muted);
  }
  /* Holds the line, so a note that arrives moves nothing. */
  .note:empty::before {
    content: '\a0';
  }
  .status[data-status='unconfirmed'] .note {
    color: var(--on-attention);
    background-color: var(--attention);
  }
  .status[data-status='fault'] .note {
    color: var(--on-error);
    background-color: var(--error);
  }
</style>
