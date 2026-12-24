/**
 * What anybody would call broken at a glance, in the part of a sheet that is on show: a word on two lines, a word that
 * runs out of its key, a key that sticks out of its row, and a key that covers another or somebody else's words.
 * Returns a sentence for each. Titles that end in dots on purpose (`.ell`) may be cut.
 */
const legible = sheet => sheet.evaluate(sheet => {
  const found = [], shown = el => el.checkVisibility({ opacityProperty: true, visibilityProperty: true })
  /** What of a box can be seen inside the lists it scrolls in, up to the sheet. */
  const seen = (el, box) => {
    let { left, top, right, bottom } = box
    for (let up = el; up && up !== sheet.parentElement; up = up.parentElement) {
      if (up === el && el.matches('button, .slide, [role="slider"]') || getComputedStyle(up).overflow === 'visible') continue
      const edge = up.getBoundingClientRect()
      left = Math.max(left, edge.left); right = Math.min(right, edge.right)
      top = Math.max(top, edge.top); bottom = Math.min(bottom, edge.bottom)
    }
    return { left, top, right, bottom }
  }
  const over = (a, b) => Math.min(a.right, b.right) - Math.max(a.left, b.left) > 1 && Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top) > 1
  const outside = (a, b) => a.left < b.left - 1 || a.right > b.right + 1 || a.top < b.top - 1 || a.bottom > b.bottom + 1

  const all = [...sheet.querySelectorAll('button, .slide, [role="slider"], select, textarea, input')].filter(shown)
  const keys = all.filter(el => !all.some(other => other !== el && other.contains(el)) && !el.matches('[data-sheet-handle]')).map(el => ({
    el, box: el.getBoundingClientRect(), seen: seen(el, el.getBoundingClientRect()),
    name: el.getAttribute('aria-label') ?? el.querySelector('input')?.getAttribute('aria-label') ?? el.textContent.trim(),
  }))
  /** The row a key stands in. With `display: contents` an element has no box, and its keys stand in the next one. */
  const row = ({ parentElement: up }) => getComputedStyle(up).display === 'contents' ? row(up) : up.getBoundingClientRect()
  for (const [at, key] of keys.entries()) {
    if (key.box.right > row(key.el).right + 1) found.push(`“${key.name}” sticks out of its row`)
    for (const other of keys.slice(at + 1)) if (over(key.seen, other.seen)) found.push(`“${key.name}” and “${other.name}” lie over each other`)
  }

  const texts = document.createTreeWalker(sheet, NodeFilter.SHOW_TEXT)
  for (let text = texts.nextNode(); text; text = texts.nextNode()) {
    const own = text.parentElement
    if (!text.data.trim() || !shown(own)) continue
    const key = keys.find(each => each.el.contains(own))
    // A hyphen, a dash or a slash is a place to break at.
    for (const { 0: word, index } of text.data.matchAll(/[^\s\-–—/]+/g)) {
      const range = document.createRange()
      range.setStart(text, index)
      range.setEnd(text, index + word.length)
      const lines = [...range.getClientRects()].filter(box => box.width > .5)
      if (new Set(lines.map(box => Math.round(box.top))).size > 1) found.push(`“${word}” is broken over ${lines.length} lines`)
      for (const line of lines) {
        // A line is higher than its letters.
        const spare = line.height * .2, letters = { left: line.left, right: line.right, top: line.top + spare, bottom: line.bottom - spare }
        if (key && !own.closest('.ell') && outside(letters, key.box)) found.push(`“${word}” runs out of its key`)
        for (const other of keys) if (other !== key && over(seen(own, letters), other.seen)) found.push(`“${other.name}” covers “${word}”`)
      }
    }
  }
  return [...new Set(found)]
})

module.exports = { legible }
if (require.main === module) throw new Error('This file only helps other checks. It runs nothing by itself.')
