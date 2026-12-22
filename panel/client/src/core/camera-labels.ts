// Strip only known suffixes. Words like "High" inside a location are meaningful.
const channel = /(?:^| (?:[-–—] )?)(?:low|medium|high) resolution channel$/i
const model = /(?:^| (?:[-–—] )?)(?:G[3-6]|AI) (Doorbell(?: Pro)?(?: PoE)?|Pro(?: Bullet)?|PTZ|Turret|Dome|Instant|Bullet|Flex)$/i

function names(label: string) {
  const full = label.trim().replace(/\s+/g, ' ').replace(channel, '') || 'Camera'
  const match = model.exec(full)
  if (!match) return { brief: full, typed: full, full }
  const location = full.slice(0, match.index)
  const type = match[1].replace(/Doorbell(?: Pro)?(?: PoE)?/i, 'Doorbell')
  const typed = location ? location + ' ' + type : type
  return { brief: location || (/^Doorbell$/i.test(type) ? type : full), typed, full }
}

// Resolve names against the whole wall, including missing cameras. A label
// must stay the same when it is the only one visible in the enlarged view.
export function cameraLabels(entries: readonly { key: string; label: string }[]) {
  const choices = entries.map(entry => names(entry.label))
  let labels = choices.map(choice => choice.brief)
  function duplicate(label: string, index: number) {
    return labels.some((other, i) => i !== index && label.toLowerCase() === other.toLowerCase())
  }
  for (const field of ['typed', 'full'] as const) {
    labels = labels.map((label, i) => duplicate(label, i) ? choices[i][field] : label)
  }

  // A name supplied by the owner may already end in a number.
  const used = new Set(labels.map(label => label.toLowerCase()))
  const result = new Map<string, string>()
  entries.forEach(({ key }, i) => {
    let label = labels[i]
    if (duplicate(label, i)) {
      let number = i + 1
      do { label = `${choices[i].brief} #${number++}` } while (used.has(label.toLowerCase()))
      used.add(label.toLowerCase())
    }
    result.set(key, label)
  })
  return result
}
