/**
 * The family countdown editor's model, its three edits and the checks its
 * controls share (OP1295). Nothing here reads a clock, a zone or the network.
 */

/** One countdown. `target_datetime` is a civil `YYYY-MM-DDTHH:mm` with no offset. */
export interface Countdown {
  readonly id: string
  readonly title: string
  readonly subtitle: string
  readonly target_datetime: string
}

/** A trusted, ordered snapshot from the host. Every accepted edit raises `revision` by one. */
export interface CountdownModel {
  readonly revision: number
  readonly active_index: number
  readonly rotation_interval_s: number
  readonly countdowns: readonly Countdown[]
}

/** Create (`id: ""`) or replace one countdown. */
export interface SaveCountdownEdit {
  command: 'save_countdown'
  revision: number
  payload: { id: string; title: string; subtitle: string; target_datetime: string }
}

export interface DeleteCountdownEdit {
  command: 'delete_countdown'
  revision: number
  payload: { id: string }
}

export interface SetRotationIntervalEdit {
  command: 'set_rotation_interval'
  revision: number
  payload: { seconds: number }
}

export type CountdownEdit = SaveCountdownEdit | DeleteCountdownEdit | SetRotationIntervalEdit

/**
 * Sends one edit. True: accepted, and the host replaced the model just before
 * resolving. False: refused, and after a conflict the host refreshed the model
 * before resolving. The editor never sends an edit again by itself.
 */
export type SubmitEdit = (edit: CountdownEdit) => Promise<boolean>

export const TITLE_MAX = 80
export const SUBTITLE_MAX = 120
export const ROTATION_MIN = 1
export const ROTATION_MAX = 120

/** What the module holds before anything is saved. */
export const EMPTY_MODEL: CountdownModel = { revision: 0, active_index: 0, rotation_interval_s: 15, countdowns: [] }

const CIVIL_MINUTE = /^(\d{4})-(\d\d)-(\d\d)T(\d\d):(\d\d)$/

function civilParts(text: string): [number, number, number, number, number] | null {
  const match = CIVIL_MINUTE.exec(text)
  if (!match) return null
  const [year, month, day, hour, minute] = match.slice(1).map(Number)
  if (year < 1 || month < 1 || month > 12 || hour > 23 || minute > 59) return null
  const leap = (year % 4 === 0 && year % 100 !== 0) || year % 400 === 0
  const days = [31, leap ? 29 : 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][month - 1]
  return day >= 1 && day <= days ? [year, month, day, hour, minute] : null
}

/** True for a real civil minute written exactly as `YYYY-MM-DDTHH:mm`: no seconds, no offset. */
export function isCivilMinute(text: string): boolean {
  return civilParts(text) !== null
}

const civilLabel = new Intl.DateTimeFormat('en-US', {
  timeZone: 'UTC',
  weekday: 'short',
  month: 'short',
  day: 'numeric',
  year: 'numeric',
  hour: 'numeric',
  minute: '2-digit',
})

/** A civil minute for reading, such as "Fri, Dec 25, 2026, 9:00 AM". Anything else is shown as it came. */
export function civilMinuteLabel(text: string): string {
  const parts = civilParts(text)
  if (!parts) return text
  // Named at the same wall time in UTC, so no local zone or daylight rule can move it.
  const time = new Date(0)
  time.setUTCFullYear(parts[0], parts[1] - 1, parts[2])
  time.setUTCHours(parts[3], parts[4], 0, 0)
  return civilLabel.format(time)
}

/** Whole seconds from 1 to 120 written in plain digits, or null. */
export function parseRotation(text: string): number | null {
  if (!/^\d{1,3}$/.test(text)) return null
  const seconds = Number(text)
  return seconds >= ROTATION_MIN && seconds <= ROTATION_MAX ? seconds : null
}

/** What stops a draft from being saved, per control. An empty object means it can go. */
export interface DraftProblems {
  title?: string
  subtitle?: string
  target?: string
}

/**
 * Checks a draft as the user typed it. Lengths count UTF-16 units, which is
 * never fewer than the characters a server counts, so a draft that passes
 * here is within the limit either way.
 */
export function draftProblems(draft: { title: string; subtitle: string; target: string }): DraftProblems {
  const problems: DraftProblems = {}
  const title = draft.title.trim()
  if (title === '') problems.title = 'Give the countdown a title.'
  else if (title.length > TITLE_MAX) problems.title = `Keep the title to ${TITLE_MAX} characters.`
  if (draft.subtitle.trim().length > SUBTITLE_MAX) problems.subtitle = `Keep the subtitle to ${SUBTITLE_MAX} characters.`
  if (draft.target === '') problems.target = 'Choose a date and time.'
  else if (!isCivilMinute(draft.target)) problems.target = 'Choose a real date and time, to the minute.'
  return problems
}
