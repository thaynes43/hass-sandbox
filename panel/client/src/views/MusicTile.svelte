<script lang="ts">
  import { onMount, untrack } from 'svelte'
  import { tileEpoch, tileRequest } from '../core/card-actions.ts'
  import { doing, idlePlayer, musicSheet } from '../core/music-sheet.ts'
  import type { Entry } from '../core/view-model.ts'
  import { arrange, assistant, detail, foreground, session, themeOpen } from '../shell/runtime.ts'
  import MusicDeck from './MusicDeck.svelte'
  import MusicLaunch from './MusicLaunch.svelte'

  // The controls of the Home card. They load after Home has painted, into space the card keeps.
  let { entry, report }: { entry: Entry; report: (text: string) => void } = $props()
  const live = session.state
  const sheet = musicSheet(untrack(() => entry.key), () => assistant.get() ? undefined : tileEpoch(),
    (_, epoch, body) => tileRequest('music', epoch, body), window.location.origin)
  onMount(() => {
    const stops = [live, detail, themeOpen, arrange, foreground, assistant].map(layer => layer.subscribe(sheet.sync))
    return () => {
      for (const stop of stops) stop()
      sheet.close()
    }
  })
  // Home already gets each change of the speaker. Only then is there something new to read.
  const reading = $derived(JSON.stringify([entry.state, entry.attributes, entry.muted]))
  $effect(() => {
    if (reading) void sheet.read()
  })

  // Nothing can be sent while the connection is away, so nothing looks as if it could be.
  const player = $derived('grants' in $live && $sheet.current || idlePlayer(entry))
  let preview = $state.raw('')
  $effect(() => report(preview || ($sheet.pending ? doing[$sheet.pending] : $sheet.note)))
</script>

{#if $sheet.launcher || !$sheet.current}<MusicLaunch url={$sheet.launcher} />{/if}
<MusicDeck {player} view={$sheet} act={(target, op, percent) => void sheet.act(target, op, percent)} preview={text => preview = text} />
