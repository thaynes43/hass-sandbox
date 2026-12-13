import { writable, type Readable } from './store.ts'

export interface VersionState {
  /** Version this page loaded with. */
  current: string | null
  updateAvailable: boolean
}

export interface VersionOptions {
  /** Resolves the deployed version, or null when it cannot be read. */
  fetchVersion: () => Promise<string | null>
  reload: () => void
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

/**
 * Polls the version file and reloads only when the display is idle. The first
 * readable version is the baseline, so a display never reloads in a loop: one
 * detected change means one reload.
 */
export class VersionWatcher {
  readonly state: Readable<VersionState>

  private readonly store = writable<VersionState>({ current: null, updateAvailable: false })
  private readonly options: Required<VersionOptions>
  private lastActivityAt: number
  private timer: ReturnType<typeof setTimeout> | null = null
  private running = false
  private reloaded = false

  constructor(options: VersionOptions) {
    this.options = {
      now: Date.now,
      pollMs: 300_000,
      idleMs: 60_000,
      busyRecheckMs: 5000,
      ...options,
    }
    this.lastActivityAt = this.options.now()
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
    let version: string | null = null
    try {
      version = await this.options.fetchVersion()
    } catch {
      version = null
    }
    if (!this.running) return
    const { current } = this.store.get()
    if (version !== null && current === null) {
      this.store.set({ current: version, updateAvailable: false })
    } else if (version !== null && version !== current) {
      this.store.set({ current, updateAvailable: true })
      this.reloadWhenIdle()
      return
    }
    this.schedule(() => void this.poll(), this.options.pollMs)
  }

  private reloadWhenIdle(): void {
    if (this.reloaded) return
    const remaining = this.options.idleMs - (this.options.now() - this.lastActivityAt)
    if (remaining > 0) {
      this.schedule(() => this.reloadWhenIdle(), Math.max(remaining, 1000))
    } else if (this.options.isBusy()) {
      this.schedule(() => this.reloadWhenIdle(), this.options.busyRecheckMs)
    } else {
      this.reloaded = true
      this.running = false
      this.options.reload()
    }
  }
}
