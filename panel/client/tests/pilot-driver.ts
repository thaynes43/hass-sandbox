// Test-only room harness. There is no production entry point or grant setter.
import { mount } from 'svelte'
import Pilot from './pilot/Pilot.svelte'
import { drain, receive, start, state, visit } from './pilot/runtime.ts'
import '../src/styles/app.css'
import '../src/styles/kitchen.css'

mount(Pilot, { target: document.body })
Object.assign(window, { driver: { drain, receive, state, visit } })
start()
