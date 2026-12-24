<script lang="ts">
  import type { Field, Value } from '../core/form-field.ts'

  // One field of a form. The gateway says what it is; the form around it says how inputs look.
  let { field: f, value, change, from, disabled }: {
    field: Field
    value: Value
    change: (value: string | number | boolean) => void
    /** Suggestions. Anything else can be typed as well. */
    from?: readonly string[]
    disabled?: boolean
  } = $props()

  const id = $props.id()
  const now = $derived(value ?? f.none)
  const timed = $derived(f.timed && String(value ?? '').length > 10)
  const off = $derived(f.off || disabled)
  const read = (e: { currentTarget: globalThis.HTMLInputElement }) =>
    change(['number', 'range'].includes(f.kind!) ? e.currentTarget.valueAsNumber : e.currentTarget.value)
</script>

{#if f.kind === 'checkbox'}
  <label class="row">
    <input type="checkbox" checked={!!now} disabled={off} onchange={e => change(e.currentTarget.checked)} />
    <span>{f.label}</span>
  </label>
{:else}
  <label class:wide={f.wide}>
    <span>{f.label}</span>
    {#if f.choices}
      <select value={now} disabled={off} onchange={e => change(e.currentTarget.value)}>
        {#each f.choices as [option, name] (option)}<option value={option}>{name}</option>{/each}
      </select>
    {:else if f.rows}
      <textarea rows={f.rows} value={String(now ?? '')} maxlength={f.length} placeholder={f.example} disabled={off} oninput={e => change(e.currentTarget.value)}></textarea>
    {:else}
      <!-- What has a value of its own is read when it is done, or that would come back while somebody types. -->
      <input type={timed ? 'text' : f.kind ?? 'text'} value={now ?? ''} required={f.required} placeholder={f.example}
        min={f.min} max={f.max} maxlength={f.length} disabled={off} list={from && id}
        oninput={e => f.none || read(e)} onchange={e => f.none && read(e)} />
      {#if from}<datalist {id}>{#each from as item (item)}<option value={item}></option>{/each}</datalist>{/if}
    {/if}
    {#if timed || f.hint}<small>{timed ? f.timed : f.hint}</small>{/if}
  </label>
{/if}

<style>
  label:not(.row) { display: grid; align-content: start; gap: 8px; min-width: 0; }
  .wide { grid-column: 1 / -1; }
</style>
