import assert from 'node:assert/strict'
import { test } from 'node:test'
import { type Literal, literals, scanCss, scanScript } from './theme-colors.ts'

/**
 * The colors that do not follow the theme, and why. Everything else takes its color from a role in
 * app.css, so that a palette can change it. A new entry needs a reason a person would accept.
 */
const KEPT: readonly { file: string; where: RegExp; why: string }[] = [
  { file: 'styles/yard.css', where: /./, why: 'the yard map draws each light in the color it shines' },
  { file: 'views/BoardFrame.svelte', where: /./, why: 'the Vestaboard is drawn as the board on the wall: black, with its own tile colors' },
  { file: 'views/BoardDetail.svelte', where: /\.hung > \*/, why: 'the frame of the hung Vestaboard is the same black board' },
  { file: 'views/CameraDetail.svelte', where: /./, why: 'camera pictures sit on black, with white words and a shade over the picture' },
  { file: 'views/CameraVideo.svelte', where: /./, why: 'camera pictures sit on black, with white words and a shade over the picture' },
  { file: 'views/Detail.svelte', where: /cctv/, why: 'the full-screen camera sits on black' },
  { file: 'views/CountdownWords.svelte', where: /./, why: 'words and their glow sit on a photo, which no palette knows' },
  { file: 'views/CountdownGlance.svelte', where: /deck-dots/, why: 'the picture dots sit on a photo' },
  { file: 'core/countdown-editor.ts', where: /^'#ffd24a'$/, why: "a new countdown's words start gold, on a photo" },
  { file: 'views/MovieDetail.svelte', where: /^\.film \.liked|^\.arrow/, why: 'a heart and the rail arrows sit on a poster' },
  { file: 'views/MovieGlance.svelte', where: /^\.heart|^\.hide/, why: 'a heart and the hide button sit on a poster' },
  { file: 'views/Poster.svelte', where: /^img/, why: 'a poster is letterboxed in black, as in a cinema' },
  { file: 'views/DeviceDetail.svelte', where: /^\.(warmth|window|lamp) |--tint/, why: "a lamp's warmth track and favorite colors, and the window and sky drawing, show real colors" },
  { file: 'core/device-details.ts', where: /hsl/, why: 'a lamp is shown in the color it is set to' },
  { file: 'views/Slider.svelte', where: /^\.mark /, why: "the white marker of a color slider and of a thermostat has a dark ring of its own, for any track" },
  { file: 'views/ColorWheel.svelte', where: /^\.wheel \{ background|--tint/, why: 'the wheel shows the colors a lamp can shine in, and its mark the one under the finger' },
  { file: 'views/Dock.svelte', where: /\.rail a/, why: "the dock's icon tints are the owner's approved set, mixed into each palette's surface and ink" },
]

const describe = (literal: Literal) => `${literal.file}: ${literal.where} = ${literal.value}`
const kept = (literal: Literal) => KEPT.some(({ file, where }) => file === literal.file && where.test(literal.where))

test('every color outside the palettes follows the theme, apart from a short list of real colors', () => {
  const found = literals()
  const loose = found.filter((literal) => !kept(literal)).map(describe)
  assert.deepEqual(loose, [], 'a fixed color that a palette cannot change: use a role from app.css, or add it to KEPT with a reason')
  // No entry outlives its color.
  for (const entry of KEPT) {
    assert.ok(found.some((literal) => literal.file === entry.file && entry.where.test(literal.where)), `KEPT has nothing left in ${entry.file} ${entry.where}`)
    assert.ok(entry.why.length > 20, entry.file)
  }
})

test('the color check sees a fixed color in every form it can be written, and leaves the palettes alone', () => {
  const css = (file: string, text: string) => {
    const out: Literal[] = []
    scanCss(file, text, out)
    return out.map((literal) => literal.value)
  }
  const code = (text: string) => {
    const out: Literal[] = []
    scanScript('core/x.ts', text, out)
    return out.map((literal) => literal.value)
  }
  // Caught: each of these is a mutation the check has to fail on.
  assert.deepEqual(css('views/X.svelte', '.a { color: #fff; }'), ['#fff'])
  assert.deepEqual(css('views/X.svelte', '.a { background: light-dark(#006959, #79e1b2); }'), ['#006959', '#79e1b2'])
  assert.deepEqual(css('views/X.svelte', '.a { box-shadow: 0 2px 4px rgba(0, 0, 0, .3); }'), ['rgba('])
  assert.deepEqual(css('views/X.svelte', '.a { color: white; border-color: Crimson; }'), ['white', 'crimson'])
  assert.deepEqual(css('views/X.svelte', '.a { --accent: #b3363e; }'), ['#b3363e'])
  assert.deepEqual(css('styles/kitchen.css', ':root { --x: #123456; }'), ['#123456'])
  assert.deepEqual(css('views/X.svelte', '.a { background: color-mix(in srgb, var(--surface), #a464ab 21%); }'), ['#a464ab'])
  assert.deepEqual(code("const tint = 'light-dark(#f0a63a, #e9b25c)'"), ['#f0a63a', '#e9b25c'])
  assert.deepEqual(code("const c = '#ff0000'"), ['#ff0000'])
  // Left alone: the palettes' own blocks and rules, a theme color shaded with black or white, and ids.
  assert.deepEqual(css('styles/app.css', ":root { --ok: light-dark(#006959, #80dfc9); } [data-palette='ha'] { --high: #d3d8db; }"), [])
  assert.deepEqual(css('styles/christmas.css', "[data-palette='christmas'] .rail a { --tint: #49bd86; }"), [])
  assert.deepEqual(css('views/X.svelte', ':global([data-palette="glass"]) .a { background: #fff3; }'), [])
  assert.deepEqual(css('views/X.svelte', '.a { background: color-mix(in srgb, var(--alarm) 80%, #000); color: var(--ink); }'), [])
  assert.deepEqual(code("goto('#top'); const id = 'face'; const at = `#${id}`"), [])
})
