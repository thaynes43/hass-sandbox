<script lang="ts">
  import { controls } from '../shell/controls.ts'
  import { session, storage, view } from '../shell/runtime.ts'
  import Room from './Room.svelte'

  let { slotId }: { slotId: string } = $props()
  // The first alarm may arrive here, including on a direct room visit. The bell is here before it,
  // and a ring asks for it once more if that failed.
  const ringing = $derived(!!$view.ringingSlots?.length)
  $effect(() => {
    void ringing
    void import('../core/timer-chime.ts').then(chime => chime.pageChime({ session, storage, view }), () => {})
  })
</script>

<Room {slotId} controls={$controls} />
