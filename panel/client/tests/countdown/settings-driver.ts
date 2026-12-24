// The panel's own countdown editor over rows in memory. No endpoint and no live persistence.
import '../app-styles.ts'
import { mount } from 'svelte'
import { countdownChannel, newDraft, type Change, type EditorRow } from '../../src/core/countdown-editor.ts'
import CountdownEditor from '../../src/views/CountdownEditor.svelte'

const row = (digit: string, part: object, locked?: string): EditorRow => ({
  key: digit.repeat(24), remaining: '3D 2H 1M', expired: false, generating: false, art: null, ...(locked && { locked }),
  draft: { ...newDraft(), title: 'Meadow walk', target: '2031-06-12T18:15', ...part },
})
let rows = [
  row('1', { prompt: 'Like https://example.invalid/lake.jpg at dusk' }),
  row('2', { title: '' }, 'Cannot be shown here'),
  row('3', { title: '', target: '' }, 'Too long to edit here'),
  row('4', { title: 'Boat trip' }, 'Too long to edit here'),
]
const sent: Change[] = []
let revision = 10
const settings = () => ({ revision: String(revision).repeat(12), seconds: 30, canAdd: true, rows })

const channel = countdownChannel({ epoch: 1, back: false }, () => 1, async (_, __, body) => {
  if (body.op === 'read') return settings()
  const change = { ...body }
  delete change.revision
  sent.push(change as unknown as Change)
  // The last one stands for a publisher that never answers.
  if (change.op === 'delete' && change.key !== '4'.repeat(24)) {
    rows = rows.filter(item => item.key !== change.key)
    revision++
  }
  return { requested: true }
})
Object.assign(window, { sent: () => sent.splice(0) })
mount(CountdownEditor, { target: document.body, props: { reading: settings(), channel, when: (target: string) => target && 'June 12', close() {} } })
