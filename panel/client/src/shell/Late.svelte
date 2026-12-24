<script lang="ts">
  import Icon from './Icon.svelte'

  // A sheet or a room whose file is on its way: its frame, its title and the way back stand where they will be.
  let { title, close, slotId }: { title: string; close: () => void; slotId?: string } = $props()
</script>

<div class="{slotId ? 'room' : 'detail'} late" data-slot={slotId} data-state="loading">
  <div class="line" class:roomhead={slotId}>
    <button type="button" class="chip close" onclick={close}><Icon name="close" />Close</button>
    <h1 class="grow ell">{title}</h1>
  </div>
  <p class="muted wait" role="status">Opening {title}…</p>
</div>
