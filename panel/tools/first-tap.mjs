import { throttle } from './budget.mjs'

export const firstTapEvidence = 'lan-loopback-first-tap'

const limits = { coldMs: 3000, warmMs: 1500 }

export function measureFirstTap(report) {
  const metrics = {}
  const failures = []
  if (report?.evidence !== firstTapEvidence) failures.push('R8 requires LAN loopback first-tap evidence')
  if (report?.chromiumMajor !== 134 || report?.cpuThrottle !== throttle) {
    failures.push(`R8 requires Chromium 134 at ${throttle}x CPU throttling`)
  }
  for (const [name, limit] of Object.entries(limits)) {
    const ms = report?.[name]
    if (!Number.isFinite(ms) || ms < 0) {
      failures.push(`R8 ${name} is missing or invalid`)
      continue
    }
    metrics[name] = ms
    if (ms > limit) failures.push(`R8 ${name} exceeded ${limit} ms`)
  }
  return { metrics, failures }
}
