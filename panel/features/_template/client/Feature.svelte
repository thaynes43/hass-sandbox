<script lang="ts">
  // Read-only sample view. It accepts one unchecked model, validates it and sends no commands.
  let { model }: { model: unknown } = $props()

  type View = { kind: 'ready'; count: number } | { kind: 'unavailable' } | { kind: 'error' }

  function view(value: unknown): View {
    if (typeof value !== 'object' || value === null || Array.isArray(value)) return { kind: 'error' }
    const keys = Object.keys(value)
    if (keys.length !== 2 || !keys.includes('status') || !keys.includes('count')) return { kind: 'error' }
    const { status, count } = value as { status: unknown; count: unknown }
    if (status === 'ready' && Number.isInteger(count) && (count as number) >= 0 && (count as number) <= 99) {
      return { kind: 'ready', count: count as number }
    }
    if (status === 'unavailable' && count === null) return { kind: 'unavailable' }
    return { kind: 'error' }
  }

  const shown = $derived(view(model))
</script>

<section class="card feature-sample" data-testid="feature-sample" data-status={shown.kind}>
  {#if shown.kind === 'ready'}
    <p class="big">{shown.count === 1 ? '1 item' : `${shown.count} items`}</p>
  {:else if shown.kind === 'unavailable'}
    <p class="muted">Unavailable</p>
  {:else}
    <p class="muted">Error</p>
  {/if}
</section>
