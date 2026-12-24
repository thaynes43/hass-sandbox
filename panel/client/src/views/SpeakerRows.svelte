<script lang="ts">
  import { onMount, untrack, type Snippet } from 'svelte'
  import { connectMusic } from '../core/music-connection.ts'
  import { lastPlayers } from '../core/music-sheet.ts'
  import type { Entry } from '../core/view-model.ts'
  import { session, view } from '../shell/runtime.ts'
  import KeyRows from './KeyRows.svelte'
  import MusicTrack from './MusicTrack.svelte'

  // A speaker in its room: how far its track is above the room's own keys, and last who plays along, as in
  // Home's Music sheet and by the same rules. Where this display may not ask, the line only shows.
  let { entry, children, tell }: { entry: Entry; children: Snippet; tell(note: string, waits: boolean): void } = $props()

  const sheet = connectMusic(untrack(() => entry.key), view.get().viewId!)
  onMount(sheet.open)
  const live = session.state
  const reading = $derived(JSON.stringify([entry.state, entry.attributes, entry.track]))
  $effect(() => {
    if (reading) void sheet.read()
  })
  $effect(() => tell($sheet.note, !!$sheet.pending))
  const player = $derived('grants' in $live ? $sheet.current : undefined)
  // The last answer keeps the place until this one is here.
  const group = $derived((player ?? (sheet.ended() ? undefined : lastPlayers.find(({ id }) => id === entry.key)))?.keys?.filter(row => row.op === 'key_group'))
</script>

<MusicTrack {entry} {player} view={$sheet} seek={sheet.seek} />
{@render children()}
{#if group}
  <div inert={!player}>
    <KeyRows rows={group} of={entry.label} asked={$sheet.choice && { key_group: $sheet.choice.value }}
      press={(row, value, more) => void sheet.choose(player!, row, value, more)} />
  </div>
{/if}

<style>
  /* Below the volume, as every long list: a house full of speakers does not push that out of sight. */
  div { order: 1; }
</style>
