import { mount } from 'svelte'
import App from './App.svelte'
import { startRuntime } from './shell/runtime.ts'
import './styles/app.css'

startRuntime()
mount(App, { target: document.body })
