/** A calendar keeps its swatch across Home, month navigation and filters. */
export function calendarColor(label: string): number {
  // Home can use the account label or a longer name for the same source.
  const name = label.trim().toLowerCase()
  if (name.includes('@') || name.includes('family')) return 2
  if (name.startsWith('holiday')) return 5
  if (name.startsWith('hot tub')) return 6
  let value = 0
  for (const char of name) value += char.charCodeAt(0)
  return value % 8
}
