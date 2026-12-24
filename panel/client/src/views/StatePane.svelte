<script lang="ts">
  import { paneKind, paneText } from '../core/status.ts'
  import Icon from '../shell/Icon.svelte'
  import { session } from '../shell/runtime.ts'

  let { label }: { label: string } = $props()

  const live = session.state
  const kind = $derived(paneKind($live))
  const waits = $derived(kind === 'connecting')
  const text = $derived(paneText(kind, label))
</script>

<div class="card pane" class:wait={waits} role="status" aria-busy={waits} data-testid="panel-state" data-state={kind}>
  <span class="badge big {waits ? 'tint' : 'warn'}">
    <Icon name={waits ? 'panel' : 'alert'} />
  </span>
  <h1>{text[0]}</h1>
  <p class="muted">{text[1]}</p>
</div>
