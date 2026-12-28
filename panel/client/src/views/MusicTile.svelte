<script lang="ts">
  import { onDestroy } from 'svelte'
  import { tileEpoch } from '../core/card-epoch.ts'
  import type { homeMusic } from '../core/music-home.ts'
  import { restingPlayer } from '../core/music-rest.ts'
  import type { Operation, Player, Sheet } from '../core/music-sheet.ts'
  import type { Entry } from '../core/view-model.ts'
  import { session } from '../shell/runtime.ts'
  import { firstTouch } from './device-press.ts'
  import MusicDeck from './MusicDeck.svelte'
  import MusicLaunch from './MusicLaunch.svelte'

  // The controls of the Home card, drawn from what Home knows of its speaker. The code that
  // asks the gateway, sends and confirms comes with the first touch.
  let { entry, report }: { entry: Entry; report: (text: string) => void } = $props()
  const live = session.state
  let music = $state.raw<ReturnType<typeof homeMusic>>()
  let view = $state.raw<Sheet>({ players: [], sending: false, confirming: false, note: '' })
  let told = $state.raw('')
  let preview = $state.raw('')
  // What a press asked for while its code was still on the way.
  let asked = $state.raw<Partial<Sheet>>()
  let gone = false
  onDestroy(() => {
    gone = true
    music?.close()
  })

  const touch = firstTouch(async () => {
    const homeMusic = await import('../core/music-home.ts').then(module => module.homeMusic)
    if (gone) throw new Error('gone')
    // What an earlier, failed load said is over.
    preview = ''
    return music = homeMusic(entry.key, (next, text) => {
      view = next
      told = text
    })
  }, state => {
    if (state === 'waiting') return
    if (state && asked) told = 'Not sent · try again'
    asked = undefined
  })
  $effect(() => music?.changed(entry))

  /** A press counts in the session it was made in, and for nobody who comes after. */
  function here() {
    const at = tileEpoch()
    return () => at !== undefined && at === tileEpoch()
  }
  function act(target: Player, op: Operation, percent?: number, since = Date.now()) {
    if (asked) return
    const track = entry.attributes.media_title
    if (!music) asked = { pending: op, sending: true, wanted: percent }
    void touch.press(code => code.press(target, op, percent, since, () => entry.attributes.media_title === track), here())
  }
  const launcher = () => touch.press(code => code.launcher(), here())

  // Nothing can be sent while the connection is away, so nothing looks as if it could be.
  const player = $derived('grants' in $live && view.current || restingPlayer(entry, 'grants' in $live))
  $effect(() => report(preview || told))
</script>

<MusicLaunch address={launcher} wake={touch.wake} />
<MusicDeck {player} view={{ ...view, ...asked }} {act} wake={touch.wake} preview={text => preview = text} />
