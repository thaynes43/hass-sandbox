<script lang="ts">
  import { controls } from '../shell/controls.ts'
  import Room from './Room.svelte'

  let { slotId }: { slotId: string } = $props()
</script>

<Room {slotId} controls={$controls} />
