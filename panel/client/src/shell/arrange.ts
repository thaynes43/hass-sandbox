import { resetOrder, saveOrder, swapSlots } from '../core/layout-change.ts'
import { EVERYDAY_LAYOUT } from '../core/layout.ts'
import { DISPLAY_ID, arrange, slotOrder, storage, type ArrangeState } from './runtime.ts'

function setOrder(order: readonly string[], undo: ArrangeState['undo']): void {
  saveOrder(storage(), DISPLAY_ID, EVERYDAY_LAYOUT, order)
  slotOrder.set([...order])
  arrange.set({ on: true, picked: null, undo })
}

/** First tap picks a group, the second swaps the two places. Tapping the picked one lets go. */
export function pickGroup(groupId: string): void {
  const state = arrange.get()
  const order = slotOrder.get()
  if (!state.on || !order.includes(groupId)) return
  if (state.picked === null || state.picked === groupId) {
    arrange.set({ ...state, picked: state.picked === groupId ? null : groupId })
    return
  }
  setOrder(swapSlots(order, state.picked, groupId), [...state.undo, order])
}

export function undoArrange(): void {
  const { on, undo } = arrange.get()
  const last = undo.at(-1)
  if (on && last) setOrder(last, undo.slice(0, -1))
}

/** Back to the default order. While arranging, Undo brings the previous order back. */
export function resetLayout(): void {
  const state = arrange.get()
  const order = slotOrder.get()
  const defaults = resetOrder(storage(), DISPLAY_ID, EVERYDAY_LAYOUT)
  slotOrder.set(defaults)
  if (state.on) arrange.set({ on: true, picked: null, undo: defaults.join() === order.join() ? state.undo : [...state.undo, order] })
}
