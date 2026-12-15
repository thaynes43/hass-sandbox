// Injected only in the offline editor test. No endpoint or live persistence.
import { mount, tick, type ComponentProps } from 'svelte'
import { fromStore, writable } from 'svelte/store'
import Editor from './Editor.svelte'

type Props = ComponentProps<typeof Editor>
type Model = Props['model']
type Edit = Parameters<Props['submit']>[0]
declare global {
  interface Window {
    initial: Model
    exchange: (edit: Edit) => Promise<{ model: Model, result: string }>
    refreshModel: (model: Model) => void
    shownRevision: () => number
  }
}

const snapshot = fromStore(writable(window.initial))
window.refreshModel = model => { snapshot.current = model }
window.shownRevision = () => snapshot.current.revision
mount(Editor, {
  target: document.body,
  props: {
    get model() { return snapshot.current },
    async submit(edit: Edit) {
      const reply = await window.exchange(edit)
      snapshot.current = reply.model
      await tick()
      return reply.result === 'saved'
    },
  },
})
