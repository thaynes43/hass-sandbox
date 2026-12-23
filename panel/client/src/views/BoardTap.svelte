<script lang="ts">
  import type { Snippet } from 'svelte'
  import { devicePress } from './device-press.ts'

  // One write button. It acts on what was shown when it was pressed. With `confirm`, the first
  // tap only changes the label, and the change lapses after a few seconds or on leaving it.
  let { act, confirm, disabled = false, main = false, label, children }: {
    act: () => void; confirm?: string; disabled?: boolean; main?: boolean; label?: string; children: Snippet
  } = $props()
  let armed = $state.raw(false)
  const { press, move, cancel, keyPress, invoke } = devicePress()

  function tap() {
    if (confirm && !armed) armed = true
    else {
      armed = false
      act()
    }
  }
  $effect(() => {
    if (disabled) armed = false
    if (!armed) return
    const timer = setTimeout(() => armed = false, 4000)
    return () => clearTimeout(timer)
  })
</script>

<button type="button" class="chip" class:primary={main && !armed} class:tint={!main && !armed} class:fail={armed} {disabled}
  aria-label={armed ? confirm : label}
  onpointerdown={event => press(event, tap)} onpointermove={move} onpointercancel={cancel}
  onkeydown={event => keyPress(event, tap)} onblur={event => { cancel(event); armed = false }}
  onclick={event => invoke(event, tap)}>{#if armed}{confirm}{:else}{@render children()}{/if}</button>

<style>
  .chip { min-height: 56px; padding: 0 18px; }
  .chip:disabled { opacity: 0.55; }
</style>
