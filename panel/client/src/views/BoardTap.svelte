<script lang="ts">
  import { ending } from '../core/opening.ts'
  import Icon from '../shell/Icon.svelte'
  import { devicePress } from './device-press.ts'

  // One write button. It acts on what was shown when it was pressed. With `confirm`, the first
  // tap only changes the label, and the change lapses after a few seconds or on leaving it.
  let { act, confirm, disabled, main, label, text, path }: {
    act: () => void; confirm?: string; disabled?: boolean; main?: boolean; label?: string; text: string
    /** An outline in front of the words. */
    path?: string
  } = $props()
  let armed = $state.raw(false)
  const { press, move, cancel, keyPress, invoke } = devicePress()

  // Discard a held press if its operation changed or its confirmation expired.
  function action() {
    const handle = act, prompt = confirm, previous = armed, shown = text
    return () => {
      if (disabled || handle !== act || confirm !== prompt || text !== shown || armed !== previous) return
      if (prompt && !previous) {
        ending() // a double tap must not answer its own question
        armed = true
      } else {
        armed = false
        handle()
      }
    }
  }
  $effect(() => {
    void act
    void confirm
    void text
    armed = false
  })
  $effect(() => {
    if (disabled) armed = false
    if (!armed) return
    const timer = setTimeout(() => armed = false, 4000)
    return () => clearTimeout(timer)
  })
</script>

<button type="button" class="chip" class:primary={main && !armed} class:fail={armed} {disabled}
  aria-label={armed ? confirm : label}
  onpointerdown={event => press(event, action())} onpointermove={move} onpointercancel={cancel}
  onkeydown={event => keyPress(event, action())} onblur={event => { cancel(event); armed = false }}
  onclick={event => invoke(event, action())}>{#if path}<Icon {path} />{/if}{armed ? confirm : text}</button>
