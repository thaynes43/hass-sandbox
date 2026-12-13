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
   * (a cached shell, a half-finished rollout) is not reloaded for it again.
   */
  reloadedFor?: string | null
  /** Resolves the deployed version, or null when it cannot be read. */
  fetchVersion: () => Promise<string | null>
  /** Loads the deployed build. `target` is the served version that asked for it. */
  reload: (target: string) => void
  /** True while something must not be interrupted, such as a pending command. */
  isBusy: () => boolean
  now?: () => number
  pollMs?: number
  idleMs?: number
  busyRecheckMs?: number
}

const VERSION_PATTERN = /^[\w.+-]{1,64}$/

export function parseVersion(body: unknown): string | null {
  if (typeof body !== 'object' || body === null || !('version' in body)) return null
  const { version } = body
  return typeof version === 'string' && VERSION_PATTERN.test(version) ? version : null
}

export const RELOAD_PARAM = 'panelVersion'

/** The version a reload was made for, read from the page's query string. */
export function reloadTargetFrom(search: string): string | null {
  return parseVersion({ version: new URLSearchParams(search).get(RELOAD_PARAM) })
}

/**
 * The address to load for `target`: the same page and hash route with the
 * target in the query. The changed query makes it a real document load that a
 * cached copy of the old address cannot answer, and it tells the next page
 * which version it was reloaded for. Nothing is stored.
 */
export function reloadUrl(href: string, target: string): string {
  const url = new URL(href)
  url.searchParams.set(RELOAD_PARAM, target)
  return url.href
}

/**
 * Compares the version compiled into the running build with the served
 * `version.json` and reloads only when the display is idle. The baseline is the
 * build itself, so an old build that is still cached, or was in flight during a
 * deploy, sees the difference on its first read. An unreadable version file
 * changes nothing and is read again at the next poll. There is no reload loop:
 * a page reloads at most once in its life, and a page opened by a reload does
 * not reload again for the same served version.
 */
export class VersionWatcher {
  readonly state: Readable<VersionState>

  private readonly store
  private readonly options: Required<VersionOptions>
  private lastActivityAt: number
  private timer: ReturnType<typeof setTimeout> | null = null
  private running = false
  private reloaded = false

  constructor(options: VersionOptions) {
    this.options = {
      reloadedFor: null,
      now: Date.now,
      pollMs: 300_000,
      idleMs: 60_000,
      busyRecheckMs: 5000,
      ...options,
    }
    this.lastActivityAt = this.options.now()
    this.store = writable<VersionState>({ current: options.current, served: null, updateAvailable: false })
    this.state = this.store
  }

  start(): void {
    if (this.running) return
    this.running = true
    void this.poll()
  }

  stop(): void {
    this.running = false
    if (this.timer !== null) clearTimeout(this.timer)
    this.timer = null
  }

  /** Call on user input. It only records a timestamp, so it is cheap on every tap. */
  noteActivity(): void {
    this.lastActivityAt = this.options.now()
  }

  private schedule(run: () => void, delay: number): void {
    if (!this.running) return
    this.timer = setTimeout(() => {
      this.timer = null
      run()
    }, delay)
  }

  private async poll(): Promise<void> {
    let served: string | null
    try {
      served = await this.options.fetchVersion()
    } catch {
      served = null
    }
    if (!this.running) return
    const { current, reloadedFor } = this.options
    if (served !== null) {
      this.store.set({ current, served, updateAvailable: served !== current })
      // Already reloaded for this version and still not on it: reloading again
      // would loop. Keep polling; a different version allows one more reload.
      if (served !== current && served !== reloadedFor) {
        this.reloadWhenIdle(served)
        return
      }
    }
    this.schedule(() => void this.poll(), this.options.pollMs)
  }

  private reloadWhenIdle(target: string): void {
    if (this.reloaded) return
    const remaining = this.options.idleMs - (this.options.now() - this.lastActivityAt)
    if (remaining > 0) {
      this.schedule(() => this.reloadWhenIdle(target), Math.max(remaining, 1000))
    } else if (this.options.isBusy()) {
      this.schedule(() => this.reloadWhenIdle(target), this.options.busyRecheckMs)
    } else {
      this.reloaded = true
      this.running = false
      this.options.reload(target)
    }
  }
}
