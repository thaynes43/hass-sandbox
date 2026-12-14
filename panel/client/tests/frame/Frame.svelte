<script lang="ts">
  import { createFrame, type Frame, type FrameOptions, type FrameView } from './frame.ts'

  // Test-mounted only (OP1198). The loader is always injected, never imported.
  let { ids, load, home, idle }: FrameOptions = $props()

  let frame: Frame | null = null
  let view = $state.raw<FrameView>({ status: 'loading', id: null, url: null, canStep: false })

  // One frame per set of props. A change of any starts a fresh one and revokes the old one's URLs.
  $effect(() => {
    const next = createFrame({ ids, load, home, idle })
    const stop = next.view.subscribe((value) => (view = value))
    frame = next
    return () => {
      stop()
      next.destroy()
      if (frame === next) frame = null
    }
  })
</script>

<section class="frame" data-testid="frame" data-status={view.status} data-idle={idle} aria-label="Photos">
  {#if view.url}
    {#key view.url}
      <img
        class="photo"
        data-testid="frame-photo"
        data-photo={view.id}
        src={view.url}
        alt=""
        draggable="false"
        onerror={(event) => frame?.broken(event.currentTarget.getAttribute('src'))}
      />
    {/key}
  {:else}
    <p class="status" data-testid="frame-status" aria-live="polite">
      {view.status === 'unavailable' ? 'Photo unavailable' : ''}
    </p>
  {/if}
  {#if idle}
    <!-- The whole surface. A touch is taken at its end and cancelled, so no click follows it onto Home. -->
    <button
      type="button"
      class="wake"
      data-testid="frame-wake"
      aria-label="Return Home"
      onclick={() => frame?.wake()}
      ontouchend={(event) => {
        event.preventDefault()
        frame?.wake()
      }}
    ></button>
  {:else}
    <button
      type="button"
      class="step previous"
      data-testid="frame-previous"
      disabled={!view.canStep}
      onclick={() => frame?.previous()}
    >
      Previous
    </button>
    <button type="button" class="step next" data-testid="frame-next" disabled={!view.canStep} onclick={() => frame?.next()}>
      Next
    </button>
  {/if}
</section>

<style>
  .frame {
    position: relative;
    display: grid;
    grid-template: minmax(0, 1fr) / minmax(0, 1fr);
    place-items: center;
    width: 100%;
    height: 100%;
    overflow: hidden;
    background-color: var(--canvas);
    color: var(--ink);
  }
  .photo {
    grid-area: 1 / 1;
    width: 100%;
    height: 100%;
    object-fit: contain;
  }
  .status {
    grid-area: 1 / 1;
    margin: 0;
    font: var(--title);
    color: var(--muted);
  }
  .wake {
    position: absolute;
    inset: 0;
    border: 0;
    background-color: transparent;
    touch-action: none;
  }
  .step {
    position: absolute;
    bottom: var(--gap);
    box-sizing: border-box;
    min-width: calc(var(--tap) * 2);
    min-height: var(--tap);
    border: 2px solid var(--line);
    border-radius: var(--control);
    background-color: var(--surface);
    color: var(--ink);
    font: var(--label);
  }
  .previous {
    left: var(--gap);
  }
  .next {
    right: var(--gap);
  }
  .step:disabled {
    border-style: dashed;
    background-color: var(--high);
    color: var(--muted);
  }
</style>
