import { mount } from 'svelte'
import App from './App.svelte'
import { startRuntime } from './shell/runtime.ts'
import './styles/app.css'
import './styles/kitchen.css'
import './styles/forecast.css'
import './styles/glass.css'
import './styles/christmas.css'
import './styles/checkers.css'
import './styles/glance.css'
import './styles/overlay.css'
import './styles/timers.css'

startRuntime()
mount(App, { target: document.body })
