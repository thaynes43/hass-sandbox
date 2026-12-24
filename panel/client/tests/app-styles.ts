// Every stylesheet a display holds once a sheet and a room are open, in the app's order.
// A browser suite that measures sheets or device banks imports this before its own components.
// app-styles.test.ts compares the list with the app, so a rule that moves cannot leave a suite unnoticed.
import '../src/styles/app.css'
import '../src/styles/kitchen.css'
import '../src/styles/forecast.css'
import '../src/styles/checkers.css'
import '../src/styles/glance.css'
import '../src/styles/overlay.css'
import '../src/styles/timers.css'
// The rules that every sheet shares are in this component's style block.
import '../src/views/Detail.svelte'
import '../src/styles/room.css'
import '../src/styles/yard.css'
// The palettes' dresses, which the theme picker brings.
import '../src/styles/glass.css'
import '../src/styles/christmas.css'
import '../src/styles/princess.css'
