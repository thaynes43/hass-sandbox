<script lang="ts">
  import { untrack } from 'svelte'
  import { firstRead, type FirstRead, type Keys, type Waiting } from '../core/first-read.ts'

  // Stands in place of keys that wait for their first answer, and gets it: it reads while it is on the sheet
  // (core/first-read.ts). Show it for as long as the answer is missing. Each session is asked anew.
  let { what, read, keys, back, refused }: {
    /** The name of the keys, a plural. */
    what: string
    /** Fails with the gateway's error. The sheet keeps the answer. */
    read: () => Promise<unknown>
    /** Of the session. Without one nothing is asked. */
    keys?: Keys
    /** Something else than a person or a new session asks. */
    back?: boolean
    /** A clear no, before any answer. Nothing is asked again. */
    refused?: () => void
  } = $props()
  let waiting = $state.raw<Waiting>('')
  let first: FirstRead
  $effect.pre(() => {
    const own = keys
    return own && untrack(() => {
      waiting = ''
      first = firstRead(() => read().then(() => { own.had = true }), next => {
        waiting = next
        if (next === 'no') refused?.()
      }, own.back || back, own.had)
      return first.close
    })
  })

  // Its place is beside the title of the sheet, where nothing else moves when it comes or goes. Whatever takes
  // this component away does not find it there, so it leaves by itself.
  let line = $state.raw<globalThis.HTMLDivElement>()
  $effect(() => {
    const own = line
    own?.closest('.detail')?.querySelector('h1')?.after(own)
    return () => own?.remove()
  })
</script>

{#if keys && waiting !== 'no'}
  <div class="row" class:wait={!waiting} data-testid="first-read" bind:this={line}>
    <p class="muted" role="status">{waiting === 'lost' ? `${what[0].toUpperCase() + what.slice(1)} are unavailable. The panel tries again by itself.` : `Loading ${what}…`}</p>
    {#if waiting === 'lost'}<button type="button" class="chip" onclick={() => first.again()}>Try again</button>{/if}
  </div>
{/if}

<style>
  /* The title keeps its words in one line, and these take two if they have to. */
  :global(h1:has(+ [data-testid='first-read'])) { flex: 1 0 auto; }
  div { min-width: 0; }
  p { font-size: 17px; line-height: 1.2; }
</style>
