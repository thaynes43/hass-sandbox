// The words on a countdown's picture, in a box of any size. The titles are made up.
import '../app-styles.ts'
import { mount } from 'svelte'
import { writable } from '../../src/core/store.ts'
import Words from './Words.svelte'

const row = writable({ title: 'Trip', text: '3D', style: undefined })
const box = document.createElement('div')
box.style.cssText = 'display:grid;grid-template:100%/100%;container-type:size'
document.body.append(box)
mount(Words, { target: box, props: { row } })
Object.assign(window, {
  show(next: never, [width, height]: number[]) {
    box.style.width = width + 'px'
    box.style.height = height + 'px'
    row.set(next)
  },
})
