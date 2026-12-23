/** Match the three UniFi sources even when Home uses a longer label. */
export function calendarColor(label: string): number {
  if (/^holiday/i.test(label)) return 5
  if (/^hot tub/i.test(label)) return 6
  return 2
}
