<script lang="ts">
  import {
    ROTATION_MAX,
    ROTATION_MIN,
    SUBTITLE_MAX,
    TITLE_MAX,
    civilMinuteLabel,
    draftProblems,
    parseRotation,
    type Countdown,
    type CountdownEdit,
    type CountdownModel,
    type SubmitEdit,
  } from './types.ts'

  // Test-mounted only (OP1295). The host owns the model and every request: this
  // component builds one edit at a time, hands it to `submit` and waits.
  let { model, submit }: { model: CountdownModel; submit: SubmitEdit } = $props()

  const uid = $props.id()

  /** A draft, a confirmation and typed rotation text each remember the revision they were made against. */
  interface Draft {
    id: string
    title: string
    subtitle: string
    target: string
    revision: number
  }
  type Field = 'title' | 'subtitle' | 'target'
  type Sending = 'save' | 'delete' | 'rotation'

  let draft = $state<Draft | null>(null)
  let touched = $state<Record<Field, boolean>>({ title: false, subtitle: false, target: false })
  let confirming = $state<{ id: string; title: string; revision: number } | null>(null)
  // Null follows the model. Text is what the user typed or stepped to, pinned to the revision it was typed at.
  let rotationText = $state<string | null>(null)
  let rotationRevision = $state(0)
  let sending = $state<Sending | null>(null)
  let notice = $state<{ kind: 'done' | 'refused'; text: string } | null>(null)
  // Set in the same turn as the press, so a second press cannot pass before the first render.
  let inFlight = false

  const busy = $derived(sending !== null)
  // One thing at a time: an open form or confirmation holds the list and the rotation until it is settled.
  const engaged = $derived(busy || draft !== null || confirming !== null)

  const problems = $derived(draft ? draftProblems(draft) : {})
  const draftValid = $derived(!problems.title && !problems.subtitle && !problems.target)
  const draftGone = $derived.by(() => {
    const id = draft?.id
    return !!id && !model.countdowns.some((countdown) => countdown.id === id)
  })
  // While an edit is out, the host may replace the model just before it answers. That is not a stale draft.
  const draftStale = $derived(draft !== null && !busy && draft.revision !== model.revision)
  const canSave = $derived(draft !== null && !busy && !draftStale && draftValid)
  const saveHint = $derived(problems.title ?? problems.target ?? problems.subtitle ?? '')

  const confirmGone = $derived.by(() => {
    const id = confirming?.id
    return !!id && !model.countdowns.some((countdown) => countdown.id === id)
  })
  const confirmStale = $derived(confirming !== null && !busy && confirming.revision !== model.revision)

  const rotationShown = $derived(rotationText ?? String(model.rotation_interval_s))
  const rotationSeconds = $derived(parseRotation(rotationShown))
  const rotationStale = $derived(rotationText !== null && !busy && rotationRevision !== model.revision)
  const canApplyRotation = $derived(!engaged && !rotationStale && rotationSeconds !== null)

  function focusFirst(node: { focus(): void }) {
    node.focus()
  }

  function openDraft(countdown: Countdown | null) {
    if (engaged) return
    notice = null
    touched = { title: false, subtitle: false, target: false }
    draft = {
      id: countdown?.id ?? '',
      title: countdown?.title ?? '',
      subtitle: countdown?.subtitle ?? '',
      target: countdown?.target_datetime ?? '',
      revision: model.revision,
    }
  }

  function askDelete(countdown: Countdown) {
    if (engaged) return
    notice = null
    confirming = { id: countdown.id, title: countdown.title, revision: model.revision }
  }

  function cancel() {
    if (busy) return
    draft = null
    confirming = null
  }

  /** The user read the notice and chose to carry their text onto the list as it is now. Nothing is sent. */
  function keepDraft() {
    if (!draft || busy || draftGone) return
    draft.revision = model.revision
    notice = null
  }

  function typeRotation(text: string) {
    if (engaged) return
    rotationText = text
    rotationRevision = model.revision
    notice = null
  }

  function stepRotation(change: number) {
    const from = rotationSeconds ?? model.rotation_interval_s
    typeRotation(String(Math.min(ROTATION_MAX, Math.max(ROTATION_MIN, from + change))))
  }

  /** Sends one edit and reports whether the host accepted it. Null: another edit is still out, so nothing was sent. */
  async function send(kind: Sending, edit: CountdownEdit): Promise<boolean | null> {
    if (inFlight) return null
    inFlight = true
    sending = kind
    notice = null
    let accepted: boolean
    try {
      accepted = (await submit(edit)) === true
    } catch {
      // A host that throws has not accepted anything. It is shown as a refusal and never sent again.
      accepted = false
    }
    // Typed rotation text outlives a save or a delete. When that edit alone moved the
    // revision the text is still about the list on screen, so it moves with it.
    if (accepted && rotationText !== null && rotationRevision === edit.revision && model.revision === edit.revision + 1) {
      rotationRevision = model.revision
    }
    inFlight = false
    sending = null
    return accepted
  }

  const REFUSED = 'Not saved. Nothing was changed.'

  async function save() {
    const current = draft
    if (!current || !canSave) return
    const accepted = await send('save', {
      command: 'save_countdown',
      revision: current.revision,
      payload: {
        id: current.id,
        title: current.title.trim(),
        subtitle: current.subtitle.trim(),
        target_datetime: current.target,
      },
    })
    if (accepted === null) return
    if (accepted) {
      draft = null
      notice = { kind: 'done', text: current.id === '' ? 'Countdown added.' : 'Countdown saved.' }
    } else {
      notice = { kind: 'refused', text: REFUSED }
    }
  }

  async function confirmDelete() {
    const current = confirming
    if (!current || busy || confirmStale) return
    const accepted = await send('delete', {
      command: 'delete_countdown',
      revision: current.revision,
      payload: { id: current.id },
    })
    if (accepted === null) return
    if (accepted) {
      confirming = null
      notice = { kind: 'done', text: 'Countdown deleted.' }
    } else {
      notice = { kind: 'refused', text: 'Not deleted. Nothing was changed.' }
    }
  }

  async function applyRotation() {
    const seconds = rotationSeconds
    if (!canApplyRotation || seconds === null) return
    const accepted = await send('rotation', {
      command: 'set_rotation_interval',
      revision: rotationText === null ? model.revision : rotationRevision,
      payload: { seconds },
    })
    if (accepted === null) return
    if (accepted) {
      rotationText = null
      notice = { kind: 'done', text: 'Rotation saved.' }
    } else {
      notice = { kind: 'refused', text: REFUSED }
    }
  }
</script>

<section class="editor" data-testid="countdown-editor" data-revision={model.revision} aria-labelledby="{uid}-heading" aria-busy={busy ? true : undefined}>
  <header class="top">
    <div class="heading">
      <h2 id="{uid}-heading">Countdowns</h2>
      <p class="count">
        {model.countdowns.length === 1 ? '1 countdown' : `${model.countdowns.length} countdowns`}
      </p>
    </div>
    <button type="button" class="primary" data-testid="new" disabled={engaged} onclick={() => openDraft(null)}>
      New countdown
    </button>
  </header>

  <div class="list-pane">
    {#if model.countdowns.length === 0}
      <p class="empty" data-testid="empty">No countdowns yet. Tap New countdown to add the first one.</p>
    {:else}
      <ol class="list" aria-label="Countdowns, in the order they rotate">
        {#each model.countdowns as countdown, index (countdown.id)}
          <li
            class="row"
            data-testid="countdown-{countdown.id}"
            data-open={draft?.id === countdown.id || confirming?.id === countdown.id ? '' : undefined}
            aria-current={index === model.active_index ? 'true' : undefined}
          >
            <div class="text">
              <p class="title ell">{countdown.title}</p>
              <p class="subtitle ell">{countdown.subtitle}</p>
              <p class="when ell">
                <time datetime={countdown.target_datetime}>{civilMinuteLabel(countdown.target_datetime)}</time>
                {#if index === model.active_index}<span class="pill">Showing now</span>{/if}
              </p>
            </div>
            <button
              type="button"
              data-testid="edit-{countdown.id}"
              aria-label="Edit {countdown.title}"
              disabled={engaged}
              onclick={() => openDraft(countdown)}
            >
              Edit
            </button>
            <button
              type="button"
              class="danger"
              data-testid="delete-{countdown.id}"
              aria-label="Delete {countdown.title}"
              disabled={engaged}
              onclick={() => askDelete(countdown)}
            >
              Delete
            </button>
          </li>
        {/each}
      </ol>
    {/if}
  </div>

  <div class="side">
    <p class="notice" data-testid="notice" data-kind={notice?.kind} role="status" aria-live="polite">{notice?.text ?? ''}</p>

    {#if draft}
      <form
        class="card form"
        data-testid="form"
        data-mode={draft.id === '' ? 'new' : 'edit'}
        aria-labelledby="{uid}-form-heading"
        novalidate
        onsubmit={(event) => {
          event.preventDefault()
          void save()
        }}
      >
        <h3 id="{uid}-form-heading">{draft.id === '' ? 'New countdown' : 'Edit countdown'}</h3>

        <div class="field">
          <label for="{uid}-title">Title</label>
          <input
            {@attach focusFirst}
            id="{uid}-title"
            type="text"
            data-testid="title"
            autocomplete="off"
            required
            maxlength={TITLE_MAX}
            disabled={busy}
            aria-invalid={touched.title && problems.title ? true : undefined}
            aria-describedby="{uid}-title-hint"
            bind:value={draft.title}
            onblur={() => (touched.title = true)}
          />
          <p class="hint" id="{uid}-title-hint" data-error={touched.title && problems.title ? '' : undefined}>
            {touched.title && problems.title ? problems.title : `${draft.title.trim().length} of ${TITLE_MAX} characters`}
          </p>
        </div>

        <div class="field">
          <label for="{uid}-subtitle">Subtitle <span class="optional">optional</span></label>
          <input
            id="{uid}-subtitle"
            type="text"
            data-testid="subtitle"
            autocomplete="off"
            maxlength={SUBTITLE_MAX}
            disabled={busy}
            aria-invalid={problems.subtitle ? true : undefined}
            aria-describedby="{uid}-subtitle-hint"
            bind:value={draft.subtitle}
            onblur={() => (touched.subtitle = true)}
          />
          <p class="hint" id="{uid}-subtitle-hint" data-error={problems.subtitle ? '' : undefined}>
            {problems.subtitle ?? `${draft.subtitle.trim().length} of ${SUBTITLE_MAX} characters`}
          </p>
        </div>

        <div class="field">
          <label for="{uid}-target">Date and time</label>
          <input
            id="{uid}-target"
            type="datetime-local"
            data-testid="target"
            required
            step="60"
            min="0001-01-01T00:00"
            max="9999-12-31T23:59"
            disabled={busy}
            aria-invalid={touched.target && problems.target ? true : undefined}
            aria-describedby="{uid}-target-hint"
            bind:value={draft.target}
            onblur={() => (touched.target = true)}
          />
          <p class="hint" id="{uid}-target-hint" data-error={touched.target && problems.target ? '' : undefined}>
            {touched.target && problems.target ? problems.target : 'The time on the clock at home.'}
          </p>
        </div>

        {#if draftStale}
          <div class="stale" data-testid="stale" role="alert">
            {#if draftGone}
              <p>This countdown was deleted on another screen. Cancel to go back to the list.</p>
            {:else}
              <p>The countdowns changed on another screen. Check the list, then keep your text or cancel.</p>
              <button type="button" data-testid="keep-draft" onclick={keepDraft}>Keep my text</button>
            {/if}
          </div>
        {:else}
          <p class="hint" id="{uid}-save-hint" data-testid="save-hint">{busy ? 'Saving…' : saveHint}</p>
        {/if}

        <div class="actions">
          <button type="button" data-testid="cancel" disabled={busy} onclick={cancel}>Cancel</button>
          <button
            type="submit"
            class="primary"
            data-testid="save"
            disabled={!canSave}
            aria-busy={sending === 'save' ? true : undefined}
            aria-describedby={draftStale ? undefined : `${uid}-save-hint`}
          >
            Save
          </button>
        </div>
      </form>
    {:else if confirming}
      <div
        class="card confirm"
        data-testid="confirm"
        role="alertdialog"
        aria-labelledby="{uid}-confirm-heading"
        aria-describedby="{uid}-confirm-text"
      >
        <h3 id="{uid}-confirm-heading">Delete this countdown?</h3>
        <p class="subject" id="{uid}-confirm-text">“{confirming.title}” will be removed for everyone. This cannot be undone.</p>
        {#if confirmStale}
          <p class="stale" data-testid="stale" role="alert">
            {confirmGone
              ? 'This countdown was already deleted on another screen. Cancel to go back to the list.'
              : 'The countdowns changed on another screen. Cancel, check the list and try again.'}
          </p>
        {:else}
          <p class="hint">{busy ? 'Deleting…' : ''}</p>
        {/if}
        <div class="actions">
          <button {@attach focusFirst} type="button" data-testid="cancel" disabled={busy} onclick={cancel}>Keep it</button>
          <button
            type="button"
            class="danger solid"
            data-testid="confirm-delete"
            disabled={busy || confirmStale}
            aria-busy={sending === 'delete' ? true : undefined}
            onclick={confirmDelete}
          >
            Delete
          </button>
        </div>
      </div>
    {:else}
      <p class="card idle">Choose a countdown to edit, or add a new one.</p>
    {/if}

    <div class="card rotation" role="group" aria-labelledby="{uid}-rotation-heading">
      <h3 id="{uid}-rotation-heading">Rotation</h3>
      <label for="{uid}-rotation">Seconds on each countdown</label>
      <div class="stepper">
        <button type="button" data-testid="rotation-down" aria-label="One second less" disabled={engaged || (rotationSeconds ?? ROTATION_MIN) <= ROTATION_MIN} onclick={() => stepRotation(-1)}>
          −
        </button>
        <input
          id="{uid}-rotation"
          type="number"
          data-testid="rotation"
          inputmode="numeric"
          required
          min={ROTATION_MIN}
          max={ROTATION_MAX}
          step="1"
          disabled={engaged}
          aria-invalid={rotationSeconds === null ? true : undefined}
          aria-describedby="{uid}-rotation-hint"
          value={rotationShown}
          oninput={(event) => typeRotation(event.currentTarget.value)}
        />
        <button type="button" data-testid="rotation-up" aria-label="One second more" disabled={engaged || (rotationSeconds ?? ROTATION_MAX) >= ROTATION_MAX} onclick={() => stepRotation(1)}>
          +
        </button>
        <button
          type="button"
          class="primary"
          data-testid="apply-rotation"
          disabled={!canApplyRotation}
          aria-busy={sending === 'rotation' ? true : undefined}
          onclick={applyRotation}
        >
          Apply
        </button>
      </div>
      <p
        class="hint"
        id="{uid}-rotation-hint"
        data-testid="rotation-hint"
        data-error={rotationSeconds === null || rotationStale ? '' : undefined}
        aria-live="polite"
      >
        {#if rotationSeconds === null}
          Enter a whole number from {ROTATION_MIN} to {ROTATION_MAX}.
        {:else if rotationStale}
          The countdowns changed on another screen. It is now {model.rotation_interval_s} seconds. Change the number to continue.
        {:else}
          Now {model.rotation_interval_s} seconds. From {ROTATION_MIN} to {ROTATION_MAX}.
        {/if}
      </p>
    </div>
  </div>
</section>

<style>
  /* Noctis navy, dark side, held here so the editor looks the same wherever it is mounted. */
  .editor {
    --cd-canvas: #242e42;
    --cd-surface: #2b374e;
    --cd-high: #35445f;
    --cd-ink: #ffffff;
    --cd-muted: #bac0c6;
    --cd-line: #4a5b7c;
    --cd-primary: #74b9ff;
    --cd-on-primary: #06203d;
    --cd-selected: #1c4f8c;
    --cd-on-selected: #e1eeff;
    --cd-attention: #75500f;
    --cd-on-attention: #ffe7bd;
    --cd-error: #7a2d35;
    --cd-on-error: #ffdcdb;
    --cd-font: Roboto, Arial, system-ui, sans-serif;
    --cd-tap: 72px;
    --cd-gap: 24px;

    color-scheme: dark;
    box-sizing: border-box;
    display: grid;
    grid-template: auto minmax(0, 1fr) / minmax(0, 1fr) 760px;
    grid-template-areas:
      'top top'
      'list side';
    gap: var(--cd-gap);
    inline-size: 100%;
    max-inline-size: 1920px;
    block-size: 100vh;
    max-block-size: min(100%, 1080px);
    padding: 32px 40px;
    overflow: hidden;
    background-color: var(--cd-canvas);
    color: var(--cd-ink);
    font: 400 22px/28px var(--cd-font);
    text-align: start;
  }
  .editor :is(h2, h3, p, ol) {
    margin: 0;
    padding: 0;
  }
  .editor :is(button, input) {
    box-sizing: border-box;
    min-block-size: var(--cd-tap);
    border: 2px solid var(--cd-line);
    border-radius: 10px;
    font: 600 22px/28px var(--cd-font);
    touch-action: manipulation;
  }
  .editor :is(button, input):focus-visible {
    outline: 4px solid var(--cd-primary);
    outline-offset: 2px;
  }

  .top {
    grid-area: top;
    display: grid;
    grid-template-columns: minmax(0, 1fr) auto;
    align-items: center;
    gap: var(--cd-gap);
  }
  h2 {
    font: 600 48px/56px var(--cd-font);
  }
  h3 {
    font: 600 30px/36px var(--cd-font);
  }
  .count {
    color: var(--cd-muted);
  }

  button {
    padding: 0 28px;
    background-color: var(--cd-surface);
    color: var(--cd-ink);
    cursor: pointer;
    -webkit-tap-highlight-color: transparent;
    user-select: none;
  }
  button:active:not(:disabled) {
    background-color: var(--cd-high);
  }
  button.primary {
    border-color: var(--cd-primary);
    background-color: var(--cd-primary);
    color: var(--cd-on-primary);
  }
  button.primary:active:not(:disabled) {
    border-color: var(--cd-on-selected);
    background-color: var(--cd-on-selected);
  }
  button.danger {
    border-color: var(--cd-error);
    color: var(--cd-on-error);
  }
  button.danger.solid,
  button.danger:active:not(:disabled) {
    background-color: var(--cd-error);
  }
  button:disabled {
    border-style: dashed;
    border-color: var(--cd-line);
    background-color: var(--cd-high);
    color: var(--cd-muted);
    cursor: default;
  }
  button[aria-busy='true'] {
    border-color: var(--cd-attention);
    background-color: var(--cd-attention);
    color: var(--cd-on-attention);
  }

  .list-pane {
    grid-area: list;
    min-block-size: 0;
    overflow-y: auto;
    overscroll-behavior: contain;
    border: 2px solid var(--cd-line);
    border-radius: 12px;
    background-color: var(--cd-surface);
  }
  .empty {
    padding: 40px;
    color: var(--cd-muted);
    font: 400 26px/34px var(--cd-font);
  }
  .list {
    list-style: none;
  }
  .row {
    display: grid;
    grid-template-columns: minmax(0, 1fr) auto auto;
    align-items: center;
    gap: 16px;
    padding: 20px 24px;
    border-block-end: 2px solid var(--cd-line);
  }
  .row[aria-current='true'] {
    background-color: var(--cd-high);
  }
  .row[data-open] {
    background-color: var(--cd-selected);
  }
  .text {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
    gap: 2px;
  }
  .title {
    font: 600 28px/36px var(--cd-font);
  }
  .subtitle,
  .when {
    color: var(--cd-muted);
  }
  /* Holds the line, so a countdown without a subtitle is as tall as one with. */
  .subtitle:empty::before {
    content: '\a0';
  }
  .row[data-open] :is(.subtitle, .when) {
    color: var(--cd-on-selected);
  }
  .pill {
    margin-inline-start: 12px;
    padding: 2px 12px;
    border-radius: 999px;
    background-color: var(--cd-selected);
    color: var(--cd-on-selected);
    font: 600 18px/24px var(--cd-font);
  }
  .ell {
    overflow: hidden;
    white-space: nowrap;
    text-overflow: ellipsis;
  }

  .side {
    grid-area: side;
    display: grid;
    grid-template-rows: auto minmax(0, 1fr) auto;
    gap: 16px;
    min-block-size: 0;
  }
  .notice {
    min-block-size: 28px;
    padding: 10px 16px;
    border-radius: 10px;
    font-weight: 600;
  }
  .notice[data-kind='done'] {
    background-color: var(--cd-selected);
    color: var(--cd-on-selected);
  }
  .notice[data-kind='refused'] {
    background-color: var(--cd-error);
    color: var(--cd-on-error);
  }
  .card {
    display: grid;
    align-content: start;
    gap: 16px;
    min-block-size: 0;
    padding: 24px;
    overflow-y: auto;
    border: 2px solid var(--cd-line);
    border-radius: 12px;
    background-color: var(--cd-surface);
  }
  .idle {
    color: var(--cd-muted);
  }
  .field {
    display: grid;
    gap: 6px;
  }
  label {
    font: 600 22px/28px var(--cd-font);
  }
  .optional {
    color: var(--cd-muted);
    font-weight: 400;
  }
  input {
    inline-size: 100%;
    padding: 0 20px;
    background-color: var(--cd-canvas);
    color: var(--cd-ink);
    font-weight: 400;
  }
  input:disabled {
    border-style: dashed;
    color: var(--cd-muted);
  }
  input[aria-invalid='true'] {
    border-color: var(--cd-on-error);
  }
  .hint {
    min-block-size: 24px;
    color: var(--cd-muted);
    font: 400 18px/24px var(--cd-font);
  }
  .hint[data-error] {
    color: var(--cd-on-error);
  }
  .stale {
    display: grid;
    grid-template-columns: minmax(0, 1fr) auto;
    align-items: center;
    gap: 16px;
    padding: 12px 16px;
    border-radius: 10px;
    background-color: var(--cd-attention);
    color: var(--cd-on-attention);
    font: 600 20px/26px var(--cd-font);
  }
  .actions {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 16px;
  }
  .subject {
    overflow-wrap: anywhere;
  }
  .stepper {
    display: grid;
    grid-template-columns: var(--cd-tap) minmax(0, 1fr) var(--cd-tap) auto;
    gap: 12px;
  }
  .stepper button:not(.primary) {
    padding: 0;
    font-size: 32px;
  }
  .stepper input {
    text-align: center;
    font: 600 28px/36px var(--cd-font);
  }
</style>
