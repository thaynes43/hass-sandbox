<script lang="ts">
  import { paneKind, paneText } from '../core/status.ts'
  import Icon from '../shell/Icon.svelte'
  import { session } from '../shell/runtime.ts'

  let { label }: { label: string } = $props()

  const live = session.state
  const kind = $derived(paneKind($live))
  const text = $derived(paneText(kind, label))
</script>

<div class="card pane" role="status" aria-busy={kind === 'connecting'} data-testid="panel-state" data-state={kind}>
  <span class="badge big" class:warn={kind !== 'connecting'} class:tint={kind === 'connecting'}>
    <Icon name={kind === 'connecting' ? 'panel' : 'alert'} />
  </span>
  <h1>{text[0]}</h1>
  <p class="muted">{text[1]}</p>
</div>
