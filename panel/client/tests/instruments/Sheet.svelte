<script lang="ts">
  import DeviceDetail from '../../src/views/DeviceDetail.svelte'
  import Icon from '../../src/shell/Icon.svelte'
  import type { PanelSession } from '../../src/core/commands.ts'
  import type { AttributeValue, Entry } from '../../src/core/view-model.ts'
  import type { Readable } from '../../src/core/store.ts'
  import { readShade, type Unit, UNIT_LABELS } from '../shades/shades.ts'
  import { MODE_LABELS, readZone, type Zone } from '../climate-actions/climate-actions.ts'
  import ShadeActions from './ShadeActions.svelte'
  import ThermostatActions from './ThermostatActions.svelte'

  let { session, target, grants, step }: {
    session: PanelSession; target: Unit | Zone; step: 1 | 0.5; grants: Readable<readonly string[]>
  } = $props()
  const live = $derived(session.state)
  const entry = $derived.by((): Entry => {
    const attributes: Record<string, AttributeValue> = {}
    if (typeof target === 'number') {
      const reading = readZone($live, target, step)
      if (reading) {
        attributes.current_temperature = reading.current
        if ('target' in reading) attributes.temperature = reading.target
        if (reading.mode === 'auto') {
          attributes.target_temp_low = reading.low
          attributes.target_temp_high = reading.high
        }
      }
      const label = target === 1 ? 'First Floor' : 'Second Floor'
      const mode = reading ? MODE_LABELS[reading.mode] : 'Unavailable'
      const { temperature: one, target_temp_low: low, target_temp_high: high } = attributes
      const wanted = one ?? (low && `${low}–${high}`)
      // The gateway sends every thermostat with its words.
      const glance = {
        label, mode, doing: mode, tone: reading ? 'on' : 'na', current: reading ? `${reading.current}` : null,
        target: wanted ? `${wanted}°` : null, unit: '°', active: '',
      } as const
      return { key: 'zone' + target, kind: 'climate', group: 'climate', label, state: reading?.mode ?? null, attributes, details: { glance } }
    }
    const state = readShade($live, target)
    const reported = $live.model?.[target]
    if (reported && typeof reported === 'object' && 'current_position' in reported &&
        typeof reported.current_position === 'number') attributes.current_position = reported.current_position
    const label = UNIT_LABELS[target] + (target === 'kitchen' ? ' Shade' : target === 'dining' ? ' Shades' : '')
    return { key: target, kind: 'cover', group: 'covers', state, label, attributes }
  })
</script>

<div class="frame">
  <header></header>
  <main>
    <section class="room">
      <div class="detail" data-testid="detail">
        <div class="line">
          <h1 class="grow ell">{entry.kind === 'climate' ? 'Climate' : 'Kitchen & Dining'}</h1>
          <Icon name={entry.group} />
        </div>
        <div class="device-sheet">
          <DeviceDetail {entry}>
            {#snippet adjustments()}
              {#if typeof target === 'number'}
                <ThermostatActions {session} {step} capabilities={$grants} zone={target} />
              {:else}
                <ShadeActions {session} capabilities={$grants} unit={target} />
              {/if}
            {/snippet}
          </DeviceDetail>
        </div>
      </div>
    </section>
  </main>
</div>
