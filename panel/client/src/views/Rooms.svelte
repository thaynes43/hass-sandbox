<script lang="ts">
  import { ROUTES, hrefFor } from '../core/router.ts'

  let { slotId }: { slotId: string } = $props()

  const rooms = ROUTES.filter((route) => route.kind === 'room')
</script>

<section class="grid" data-view={slotId} aria-label="Rooms">
  {#each rooms as room (room.id)}
    <a class="card stack tile" style:grid-column="span 3" href={hrefFor(room.id)} data-room={room.id}>
      <span class="title">{room.label}</span>
      <span class="muted">Fixture room</span>
    </a>
  {/each}
</section>
