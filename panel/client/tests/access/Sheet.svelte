<script lang="ts">
  import AccessDetail from '../../src/views/AccessDetail.svelte'
  import type { PanelSession } from '../../src/core/commands.ts'
  import type { Readable } from '../../src/core/store.ts'
  import type { Entry } from '../../src/core/view-model.ts'
  import { DEFAULT_LABELS, isEnabled, readAccess, type AccessKind } from './access-control.ts'
  import ConfirmActions from './ConfirmActions.svelte'

  // OP1185 exposes two typed targets. Never infer action eligibility from a label.
  let { session, kind, grants }: {
    session: PanelSession; kind: AccessKind; grants: Readable<readonly string[]>
  } = $props()
  const live = $derived(session.state)
  const label = $derived(DEFAULT_LABELS[kind])
  const group = $derived(kind === 'lock' ? 'locks' : 'garage')
  const entry = $derived.by((): Entry => ({
    key: kind, group, label, state: readAccess($live, kind),
    kind: kind === 'lock' ? 'lock' : 'cover',
    attributes: kind === 'garage' ? { device_class: 'garage' } : {},
  }))
</script>

<div class="frame">
  <header></header>
  <main>
    <section class="home">
      <div class="detail" data-testid="detail">
        <!-- The same frame as Detail.svelte: a sheet over Home with its handle and title row. -->
        <button type="button" class="sheet-handle" aria-label="Dismiss details"><span></span></button>
        <div class="line">
          <button type="button" class="chip close">Close</button>
          <h1 class="grow ell">{kind === 'lock' ? 'Locks' : 'Garage'}</h1>
        </div>
        <AccessDetail entries={[entry]} {group} now={0} epoch={$live.epoch}>
          {#snippet adjustments(tile)}
            {#if tile.key === kind && isEnabled(kind, $grants)}
              <ConfirmActions {session} {kind} capabilities={$grants} {label} />
            {/if}
          {/snippet}
        </AccessDetail>
      </div>
    </section>
  </main>
</div>
