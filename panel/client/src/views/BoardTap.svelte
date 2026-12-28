<script lang="ts">
  /* global addEventListener, removeEventListener */
  import Icon from '../shell/Icon.svelte'
  import { devicePress } from './device-press.ts'

  // One write button. It acts on what was shown when it was pressed. With `confirm`, the first
  // tap only changes the label, and the change lapses after a few seconds or on leaving it.
  // The question comes up under the finger that asked for it, so it takes no answer before the finger has been off it for a second.
  let { act, confirm, disabled, main, label, text, path, of }: {
    act: () => void; confirm?: string; disabled?: boolean; main?: boolean; label?: string; text: string
    /** An outline in front of the words. */
    path?: string
    /** What the question is about. If that is another thing by now, nobody has been asked about it. */
    of?: string
  } = $props()
  /** 1 while the question is new, 2 when it takes an answer. */
  let armed = $state.raw(0)
  /** Another reading with the same words is no other key, so the question stays. */
  const words = $derived(text + confirm + of)
  const { press, move, cancel, keyPress, invoke } = devicePress()

  // Discard a held press if its operation changed or its confirmation expired.
  function action() {
    const handle = act, previous = armed, shown = words
    return () => {
      if (disabled || handle !== act || shown !== words || armed !== previous) return
      if (confirm && !previous) {
        armed = 1
      } else if (previous !== 1) {
        armed = 0
        handle()
      }
    }
  }
  $effect(() => {
    void act
    void words
    armed = 0
  })
  $effect(() => {
    if (disabled) armed = 0
    if (!armed) return
    // It is not `disabled` meanwhile: the browser may take the focus away from such a key, and leaving it ends the question.
    let timer: ReturnType<typeof setTimeout> | undefined
    const start = () => {
      clearTimeout(timer)
      timer = armed === 1 ? setTimeout(() => armed = 2, 1000) : setTimeout(() => armed = 0, 3000)
    }
    start()
    // Each press starts the time anew, so whoever taps on and on never answers. Heard at the window: a press that comes too
    // early (opening.ts) never reaches the key.
    addEventListener('pointerdown', start, true)
    return () => {
      clearTimeout(timer)
      removeEventListener('pointerdown', start, true)
    }
  })
</script>

<button type="button" class="chip" class:primary={main && !armed} class:fail={armed} {disabled}
  aria-label={armed ? confirm : label} aria-disabled={armed === 1 || undefined}
  onpointerdown={event => press(event, action())} onpointermove={move} onpointercancel={cancel}
  onkeydown={event => keyPress(event, action())} onblur={event => { cancel(event); armed = 0 }}
  onclick={event => invoke(event, action())}>{#if path}<Icon {path} />{/if}{armed ? confirm : text}</button>
