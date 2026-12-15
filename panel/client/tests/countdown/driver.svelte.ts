// Injected only in the offline editor test. No endpoint or live persistence.
import { mount, tick, type ComponentProps } from 'svelte'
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

let snapshot = $state.raw(window.initial)
window.refreshModel = model => { snapshot = model }
window.shownRevision = () => snapshot.revision
mount(Editor, {
  target: document.body,
  props: {
    get model() { return snapshot },
    async submit(edit: Edit) {
      const reply = await window.exchange(edit)
      snapshot = reply.model
      await tick()
      return reply.result === 'saved'
    },
  },
})
