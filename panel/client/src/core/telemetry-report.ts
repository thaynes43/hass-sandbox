import type { Metrics } from './telemetry.ts'

/**
 * The last telemetry report as Diagnostics shows it, in whole numbers. The collector gives only its own ten
 * names and takes no value that is not a number from 0, so nothing is left to check here.
 */
export const reportText = (report: Metrics): string =>
  JSON.stringify(report, (_, value) => value > 0 ? Math.round(value) : value)
