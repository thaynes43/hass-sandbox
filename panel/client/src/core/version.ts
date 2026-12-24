import { writable, type Readable } from './store.ts'

export interface VersionState {
  /** Version compiled into the build that is running. */
  current: string
  /** Version the server last reported, or null while it has not been readable. */
  served: string | null
  updateAvailable: boolean
}

export interface VersionOptions {
  /** Version compiled into the running build. It is the baseline, not the first fetch. */
  current: string
  /**
   * The served version this page was already reloaded for, when it was opened
   * by such a reload. A page that still does not match that version afterwards
   * (a cached shell, a half-finished rollout) retries, a bounded number of times.
   */
  reloadedFor?: string | null
  /** How many reloads have been made for `reloadedFor`, the one that opened this page included. */
  reloadAttempts?: number
  /** Resolves the deployed version, or null when it cannot be read. */
  fetchVersion: () => Promise<string | null>
  /**
   * Loads the deployed build. `target` is the served version that asked for it
   * and `attempt` counts the reloads made for it, this one included.
   */
  reload: (target: string, attempt: number) => void
  /** True while something must not be interrupted, such as a pending command. */
  isBusy: () => boolean
  /** True while a sheet or an editor is open, which a reload would close under someone's hands. */
  isOpen?: () => boolean
  now?: () => number
  pollMs?: number
  idleMs?: number
  busyRecheckMs?: number
  /** The idle wait when a file is missing and nothing is open. */
  brokenIdleMs?: number
  /** Most reloads ever made for one served version, across page loads. */
  maxReloadAttempts?: number
  /** A page opened by a reload waits this long before the first retry. It doubles per retry. */
  retryBaseMs?: number
  /** Upper bound for the wait before a retry. */
  retryCapMs?: number
}

/** Holds a reload back while something is open, but only so long after it opened. */
export function heldFor(open: Readable<unknown>, ms: number): () => boolean {
  let since = -Infinity
  open.subscribe(value => { since = value ? Date.now() : -Infinity })
  return () => Date.now() - since < ms
}

/**
 * Holds a reload back for what was typed or picked in an open sheet, until the sheet closes, but only so long
 * after the last touch: a forgotten form must not keep a wall on an old build. No form has to tell of its
 * typing. `unsaved` asks those that mark their changes, because a button or a slider types nothing.
 */
export function draftHold(sheet: Readable<unknown>, unsaved: () => boolean, ms: number) {
  let open = false
  let typed = false
  let touched = -Infinity
  sheet.subscribe(value => {
    open = !!value
    typed &&= open
  })
  return {
    /** Call on every touch, key and input. `typing`: it changed a field. */
    touch(typing: boolean): void {
      touched = Date.now()
      typed ||= typing && open
    },
    holds: () => (typed || unsaved()) && Date.now() - touched < ms,
  }
}

const VERSION_PATTERN = /^[\w.+-]{1,64}$/

export function parseVersion(body: unknown): string | null {
  if (typeof body !== 'object' || body === null || !('version' in body)) return null
  const { version } = body
  return typeof version === 'string' && VERSION_PATTERN.test(version) ? version : null
}

/**
 * Whether a resource timing entry is a script or a style file that did not load.
 * An error status is enough, with or without a page of its own. Status 0 means no
 * answer, but some browsers also use it for a delivered file, which has a body.
 */
export function fileMissing(entry: { name: string; responseStatus?: number; decodedBodySize: number }): boolean {
  const { name, responseStatus: status = 200, decodedBodySize } = entry
  return /\.(js|css)$/.test(name) && (status >= 400 || (status === 0 && !decodedBodySize))
}

export const RELOAD_PARAM = 'panelVersion'
export const RELOAD_ATTEMPT_PARAM = 'panelReload'

/** The version a reload was made for, read from the page's query string. */
export function reloadTargetFrom(search: string): string | null {
  return parseVersion({ version: new URLSearchParams(search).get(RELOAD_PARAM) })
}

/**
 * How many reloads were made for that version, read from the same query
 * string: 0 when the page was not opened by a reload, and 1 for an address
 * with a target and no count. A count that cannot be read is treated as used
 * up, so a damaged address can stop retries but never restart them.
 */
export function reloadAttemptsFrom(search: string): number {
  if (reloadTargetFrom(search) === null) return 0
  const raw = new URLSearchParams(search).get(RELOAD_ATTEMPT_PARAM)
  if (raw === null) return 1
  return /^[1-9]\d{0,3}$/.test(raw) ? Number(raw) : Number.MAX_SAFE_INTEGER
}

/**
 * The address to load for `target`: the same page and hash route with the
 * target and the attempt number in the query. The changed query makes it a
 * real document load that a cached copy of the old address cannot answer, and
 * it tells the next page which version it was reloaded for and how often.
 * Nothing is stored, so this works the same with browser storage disabled.
 */
export function reloadUrl(href: string, target: string, attempt = 1): string {
  const url = new URL(href)
  url.searchParams.set(RELOAD_PARAM, target)
  url.searchParams.set(RELOAD_ATTEMPT_PARAM, String(attempt))
  return url.href
}

/**
 * Compares the version compiled into the running build with the served
 * `version.json` and reloads only when the display is idle. A reload that had
 * to wait reads the version again at the moment the display is idle, and acts
 * on that read alone. The baseline is the
 * build itself, so an old build that is still cached, or was in flight during a
 * deploy, sees the difference on its first read. An unreadable version file
 * changes nothing and is read again at the next poll.
 *
 * A reload can come back with the old build (a cached index, a half-finished
 * rollout). The page it opened then retries for the same served version, but
 * only after a wait that doubles per retry, only after reading the version
 * again, only when idle, and at most `maxReloadAttempts` times in total. The
 * count travels in the address, so it holds across page loads. There is no
 * reload loop: a page reloads at most once in its life, every retry is
 * delayed, and once the attempts are used up only a different served version
 * earns another reload.
 */
export class VersionWatcher {
  readonly state: Readable<VersionState>

  readonly #store
  private readonly options: Required<VersionOptions>
  #startedAt: number
  #lastActivityAt: number
  private timer: ReturnType<typeof setTimeout> | null = null
  #running = false
  #reloaded = false
  #broken = false
  #late = 0

  constructor(options: VersionOptions) {
    this.options = {
      reloadedFor: null,
      reloadAttempts: 1,
      isOpen: () => true,
      now: Date.now,
      pollMs: 300_000,
      idleMs: 60_000,
      busyRecheckMs: 5000,
      brokenIdleMs: 2000,
      maxReloadAttempts: 4,
      retryBaseMs: 120_000,
      retryCapMs: 1_800_000,
      ...options,
    }
    // An explicit undefined must not erase the default the bound depends on.
    this.options.reloadAttempts = options.reloadAttempts ?? 1
    this.#startedAt = this.options.now()
    this.#lastActivityAt = this.#startedAt
    this.#store = writable<VersionState>({ current: options.current, served: null, updateAvailable: false })
    this.state = this.#store
  }

  start(): void {
    if (this.#running) return
    this.#running = true
    void this.#poll()
  }

  stop(): void {
    this.#running = false
    if (this.timer !== null) clearTimeout(this.timer)
    this.timer = null
  }

  /** Call on user input. It only records a timestamp, so it is cheap on every tap and key. */
  noteActivity(): void {
    this.#lastActivityAt = this.options.now()
  }

  /**
   * Call when a file of this build could not be loaded. The browser keeps the
   * failure of a script for as long as the page lives, so no later tap can load
   * it, and after a rollout no old file comes back. Only a new page has them
   * all. The version is read at once, and every few
   * seconds while the server does not answer. The page then reloads as it does
   * for a new version, with the same limits, but without the idle minute when
   * nothing is open.
   */
  fileFailed(): void {
    if (this.#broken) return
    this.#broken = true
    this.#look()
  }

  /**
   * Call when someone is told that a file does not come. It counts like a failed one until the function that this
   * returns is called: one that is only late may still come, and then nothing is wrong with the page.
   */
  fileLate(): () => void {
    this.#late += 1
    this.#look()
    return () => { this.#late -= 1 }
  }

  get #missing(): boolean {
    return this.#broken || this.#late > 0
  }

  #look(): void {
    // Without a timer the watcher is stopped, or a read is under way that will see this.
    if (this.timer === null) return
    clearTimeout(this.timer)
    this.timer = null
    void this.#poll()
  }

  /** Call when someone asks for a missing file again. Only a new page has it, so that is due at once, as for a new fault. */
  again(): void {
    const { brokenIdleMs, now } = this.options
    this.#startedAt = -Infinity
    this.#lastActivityAt = now() - brokenIdleMs
    this.#broken = false
    this.fileFailed()
  }

  private schedule(run: () => void, delay: number): void {
    if (!this.#running) return
    this.timer = setTimeout(() => {
      this.timer = null
      run()
    }, delay)
  }

  async #poll(): Promise<void> {
    let served: string | null
    try {
      served = await this.options.fetchVersion()
    } catch {
      served = null
    }
    if (!this.#running) return
    const { current, busyRecheckMs } = this.options
    const pollMs = this.#missing && served === null ? busyRecheckMs : this.options.pollMs
    if (served !== null) {
      this.#store.set({ current, served, updateAvailable: served !== current })
      if (served !== current || this.#missing) {
        const attempt = this.#nextAttempt(served)
        // The retries for this version are used up: keep polling and stay put.
        // A different version is new information and starts again at one.
        if (attempt !== null) {
          // The first reload for a version only waits for idle. A retry also
          // waits out its delay, and this fresh read is what says it is still due.
          const wait = attempt === 1 ? 0 : this.#startedAt + this.#retryDelay(attempt) - this.options.now()
          // The read that just finished is what makes this target current. Idle
          // and busy are judged here, after the fetch, never from before it.
          if (wait <= 0) this.#reloadWhenIdle(served, attempt, true)
          else this.schedule(() => void this.#poll(), Math.min(wait, pollMs))
          return
        }
      }
    }
    this.schedule(() => void this.#poll(), pollMs)
  }

  /** The number the next reload for `served` would carry, or null when none is left. */
  #nextAttempt(served: string): number | null {
    const { reloadedFor, reloadAttempts, maxReloadAttempts, retryCapMs, now } = this.options
    if (served !== reloadedFor) return 1
    // A page that has run this long was loaded well. A file it misses now is a new fault.
    if (this.#missing && now() - this.#startedAt >= retryCapMs) return 1
    // A count that is not a positive integer cannot be trusted to bound anything.
    if (!Number.isSafeInteger(reloadAttempts) || reloadAttempts < 1) return null
    return reloadAttempts < maxReloadAttempts ? reloadAttempts + 1 : null
  }

  /** How long a page opened by attempt `attempt - 1` waits before making `attempt`. */
  #retryDelay(attempt: number): number {
    const { retryBaseMs, retryCapMs } = this.options
    return Math.min(retryCapMs, retryBaseMs * 2 ** Math.min(attempt - 2, 16))
  }

  /**
   * Reloads for `target` once the display is idle and nothing is pending.
   * `fresh` says `target` was read from the server in this same turn. A target
   * that had to wait (for idle, or for a pending command) is old by the time
   * the display is finally idle: the rollout may have moved on or been
   * withdrawn. So the wait ends in another read, not in a reload, and that
   * read decides again from the start: the version, the attempt and its delay,
   * then activity and pending work as they are after the fetch.
   */
  #reloadWhenIdle(target: string, attempt: number, fresh: boolean): void {
    if (this.#reloaded) return
    const { idleMs, brokenIdleMs, busyRecheckMs, isOpen, now } = this.options
    const quiet = now() - this.#lastActivityAt
    const wait = (this.#missing && !isOpen() ? brokenIdleMs : idleMs) - quiet
    // With a file missing, look again soon: the open sheet may close.
    const remaining = this.#missing ? Math.min(wait, busyRecheckMs) : wait
    if (remaining > 0) {
      this.schedule(() => this.#reloadWhenIdle(target, attempt, false), Math.max(remaining, 1000))
    } else if (this.options.isBusy()) {
      this.schedule(() => this.#reloadWhenIdle(target, attempt, false), this.options.busyRecheckMs)
    } else if (!fresh) {
      void this.#poll()
    } else {
      this.#reloaded = true
      this.#running = false
      this.options.reload(target, attempt)
    }
  }
}
