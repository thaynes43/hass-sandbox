<script lang="ts">
  import { NOT_REPORTED, comfortView } from '../core/comfort-view.ts'
  import { attributeRows, describe, type Entry } from '../core/view-model.ts'

  // Read only: the entries of one detail and the shared clock. Nothing here acts on a device.
  let { entries, now }: { entries: readonly Entry[]; now: number } = $props()

  const comfort = $derived(comfortView(entries, now))
</script>

<div class="comfort" data-testid="climate-detail">
  {#if comfort.zones.length > 0}
    <div class="zones">
      {#each comfort.zones as zone (zone.entry.key)}
        <article class="card fact" data-testid="detail-{zone.entry.key}" data-tone={zone.tone}>
          <h2>{zone.entry.label}</h2>
          {#if zone.live}
            <div class="temps">
              {#each zone.temps as [name, value] (name)}
                <p class="temp">
                  <span class="muted">{name}</span>
                  <span class={value ? 'num' : 'none'}>{value ?? NOT_REPORTED}</span>
                </p>
              {/each}
            </div>
          {:else}
            <p class="big">{zone.mode}</p>
          {/if}
          <dl class="facts status">
            {#each zone.status as [name, value] (name)}
              <dt class="muted">{name}</dt>
              <dd>{value}</dd>
            {/each}
          </dl>
          <dl class="facts">
            {#each zone.rows as [name, value] (name)}
              <dt class="muted">{name}</dt>
              <dd>{value}</dd>
            {/each}
          </dl>
        </article>
      {/each}
    </div>
  {/if}
  {#if comfort.others.length > 0}
    <div class="rest">
      {#each comfort.others as entry (entry.key)}
        {@const reading = describe(entry, now)}
        <article class="card fact" data-testid="detail-{entry.key}" data-tone={reading.tone}>
          <h2>{entry.label}</h2>
          <p class={reading.note ? 'full' : 'big'}>{reading.value}</p>
          {#if reading.title !== entry.label}
            <p>{reading.title}</p>
          {/if}
          {#if reading.detail}
            <p class="muted">{reading.detail}</p>
          {/if}
          <dl class="facts">
            {#each attributeRows(entry, now) as [name, value] (name)}
              <dt class="muted">{name}</dt>
              <dd>{value}</dd>
            {/each}
          </dl>
        </article>
      {/each}
    </div>
  {/if}
  {#if entries.length === 0}
    <p class="card muted">This is no longer reported.</p>
  {/if}
</div>

<style>
  /* Takes the place of the sheets: the rest of the detail, scrolled by touch. Colors come from the role tokens. */
  .comfort {
    display: flex;
    flex: 1;
    flex-direction: column;
    gap: var(--gap);
    min-height: 0;
    overflow-y: auto;
    touch-action: pan-y;
  }

  /* Thermostats side by side, up to four across, then on another row. */
  .zones,
  .rest {
    display: grid;
    flex: none;
    grid-template-columns: repeat(auto-fit, minmax(400px, 1fr));
    gap: var(--gap);
  }

  .rest {
    grid-template-columns: repeat(3, minmax(0, 1fr));
    align-items: start;
  }

  .temps {
    display: flex;
    flex-wrap: wrap;
    align-items: flex-end;
    gap: 8px 40px;
  }

  .temp {
    display: flex;
    flex-direction: column;
  }

  .num {
    font: var(--headline);
    letter-spacing: -1.5px;
  }

  .temp:first-child > .num {
    font: var(--display);
    letter-spacing: -3px;
  }

  .none {
    color: var(--muted);
    font: var(--title);
    font-style: italic;
  }

  .status > dd {
    font: var(--title);
  }
</style>
