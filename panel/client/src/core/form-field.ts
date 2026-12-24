export type Value = string | number | boolean | undefined

/** One field of a form, as the gateway describes it. `FormField.svelte` draws it. */
export interface Field {
  key: string
  label: string
  /** Of the input. Without one it is a line of text, or several with `rows`. */
  kind?: 'number' | 'date' | 'time' | 'datetime-local' | 'checkbox' | 'color' | 'range'
  rows?: number
  required?: boolean
  /** It is shown, and nobody can change it. */
  off?: boolean
  /** It takes the whole width. */
  wide?: boolean
  hint?: string
  example?: string
  min?: number
  max?: number
  length?: number
  /** What counts if the settings do not name it. */
  none?: number | boolean
  /** The field only counts while this one is on. */
  with?: string
  /** What may be chosen, and nothing else. */
  choices?: [string, string][]
  /** Where suggestions come from. The form knows them by this name. */
  from?: string
  /** Of a date: what to say of one with a time. That is text, or a date input would lose it. */
  timed?: string
}
