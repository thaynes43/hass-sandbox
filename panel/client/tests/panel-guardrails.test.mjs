import assert from 'node:assert/strict'
import { readFileSync, readdirSync } from 'node:fs'
import { posix as path } from 'node:path'
import { test } from 'node:test'
import { inspectPanel } from './panel-guardrails.mjs'

const root = new URL('../', import.meta.url)

function filesUnder(directory) {
  return readdirSync(new URL(directory + '/', root), { withFileTypes: true }).flatMap((entry) => {
    const file = path.join(directory, entry.name)
    if (entry.isDirectory()) return filesUnder(file)
    return /\.(svelte|[cm]?[jt]sx?|css)$/.test(file) ? [file] : []
  })
}

const sources = new Map(['index.html', ...filesUnder('src')].map((file) =>
  [file, readFileSync(new URL(file, root), 'utf8')],
))

test('connected client source holds the Home and idle guardrails', (t) => {
  const { violations, coverage } = inspectPanel(sources)
  t.diagnostic(JSON.stringify(coverage))
  assert.deepEqual(violations, [])
})

test('a browser check that only another one can start says so, and does not end as if it had passed', () => {
  for (const file of filesUnder('../runtime/tests').filter(file => file.endsWith('.cjs'))) {
    const text = readFileSync(new URL(file, root), 'utf8')
    // Either it says what happens when it is started, or it starts by itself on every way in.
    if (/^module\.exports = /m.test(text)) assert.match(text, /^if \(require\.main === module\) /m, file)
  }
})

const regressions = [
  ['a changed theme import', 'src/App.svelte', "void import('./views/Theme.svelte')", "void import('./Other.svelte')", /R11.*untraced component Theme/],
  ['a picker stylesheet that is not a dress', 'src/views/Theme.svelte', "import '../styles/glass.css'", "import '../styles/other.css'", /R11.*Theme\.svelte unsupported external, dynamic or asset import/],
  ['a dress bound to a name', 'src/views/Theme.svelte', "import '../styles/glass.css'", "import dress from '../styles/glass.css'", /R11.*Theme\.svelte unsupported external, dynamic or asset import/],
  ['a remote picture in a dress', 'src/styles/princess.css', 'url("data:image/svg+xml,', 'url("https://pictures.example/castle.svg?', /R11.*princess\.css CSS asset in background/],
  ['an inline picture on Home', 'src/styles/app.css', '* {\n  box-sizing: border-box;\n}', '* {\n  box-sizing: border-box;\n}\nbody { background: url("data:image/svg+xml,<svg/>") }', /R11.*app\.css CSS asset in background/],
  ['a dress picture beside another image', 'src/styles/princess.css', 'url("data:image/svg+xml,', 'image-set("x.png" 1x), url("data:image/svg+xml,', /R11.*princess\.css CSS asset in background/],
  ['a dress picture placed beside a second picture', 'src/styles/princess.css', '") center top var(--pad) / auto var(--badge) no-repeat;', '") center top var(--pad) / auto var(--badge) no-repeat, url(x.png);', /R11.*princess\.css CSS asset in --charm/],
  ['a dress in another view', 'src/views/Dock.svelte', '<script lang="ts">', "<script lang=\"ts\">\n  import '../styles/glass.css'", /R11.*Dock\.svelte unsupported external, dynamic or asset import/],
  ['a changed Arrange import', 'src/App.svelte', "void import('./views/ArrangeBar.svelte')", "void import('./Other.svelte')", /R11.*untraced component ArrangeBar/],
  ['a changed alarm import', 'src/views/GroupCard.svelte', "void import('./TimerAlarm.svelte')", "void import('./Other.svelte')", /R11.*untraced component TimerAlarm/],
  ['a changed dismiss import', 'src/views/MovieGlance.svelte', "void import('./MovieDismiss.svelte')", "void import('./Other.svelte')", /R11.*untraced component Dismiss/],
  ['a dismiss cross on a display that only looks', 'src/views/MovieGlance.svelte', 'room > 2 && $homeActs', 'room > 2', /R11.*untraced component Dismiss/],
  ['a Home that acts without grants', 'src/shell/runtime.ts', 'homeActs.set(!!grants(state)?.length)', 'homeActs.set(true)', /R11.*runtime\.ts homeActs must follow the grants alone/],
  ['a second say in whether Home acts', 'src/views/MovieGlance.svelte', "let asked = $state.raw('')", "let asked = $state.raw('')\n  homeActs.set(true)", /R11.*homeActs must follow the grants alone/],
  ['a sub-second hold on a view change', 'src/core/session.ts', 'GRACE_MS = 1000', 'GRACE_MS = 100', /R12.*session\.ts.*sub-second/],
  ['a dismiss question for another title', 'src/views/MovieGlance.svelte', 'name(row) === asked', 'asked', /R11.*untraced component Dismiss/],
  ['a poster from another address', 'src/views/Poster.svelte', '$held.get(revision)?.src', "'https://posters.example/' + revision", /R11.*Poster.*<img>/],
  ['a second image beside a poster', 'src/views/Poster.svelte', '{:else}', '<img src={revision} alt="" />{:else}', /R11.*Poster.*<img>/],
  ['a first read that is asked again without a pause', 'src/core/first-read.ts', '1000 + ms + Math.random()', 'ms + Math.random()', /R12.*first-read\.ts.*sub-second/],
  ['a faster poster retry', 'src/core/posters.ts', '10_000', '100', /R12.*posters\.ts.*sub-second/],
  ['an embedded alarm frame', 'src/views/TimerAlarm.svelte', '</button>', '<iframe></iframe></button>', /R11.*TimerAlarm.*<iframe>/],
  ['a timer bar that changes layout', 'src/views/TimerAlarm.svelte', 'style:transform="scaleX({facts.share})"', 'style:width="{facts.share * 100}%"', /R11.*TimerAlarm.*StyleDirective/],
  ...['CalendarAgenda', 'NoticeDetail', 'TimerDetail', 'CountdownDetail'].map(name => [
    `a changed ${name} import`, 'src/views/Detail.svelte', `void import('./${name}.svelte')`,
    "void import('./Other.svelte')", new RegExp(`R11.*untraced component ${name}`),
  ]),
  ['an eager calendar detail', 'src/views/Detail.svelte', "let CalendarAgenda = $state.raw<typeof import('./CalendarAgenda.svelte').default>()", "import CalendarAgenda from './CalendarAgenda.svelte'", /R11.*CalendarAgenda must load on demand/],
  ['a timer switch without Countdown', 'src/views/Detail.svelte', "homeGroup === 'timers' || homeGroup === 'countdown'", "homeGroup === 'timers'", /R11.*untraced component CountdownDetail/],
  ['an embedded calendar event', 'src/views/CalendarBrowser.svelte', '</article>', '<iframe></iframe></article>', /R11.*CalendarBrowser.*<iframe>/],
  ['a submission target in the calendar editor', 'src/views/CalendarEditor.svelte', 'type="date"', 'type="date" formaction="/submit"', /R11.*CalendarEditor.*<input>/],
  ['a file input in the calendar editor', 'src/views/CalendarEditor.svelte', 'type="date"', 'type="file"', /R11.*CalendarEditor.*<input>/],
  ['a repeat count in a pattern', 'src/views/PhotoFilter.svelte', 'pattern="[0-9][0-9]-', 'pattern="[0-9]{2}-', /R11.*PhotoFilter.*pattern/],
  ['a pattern with a range of counts', 'src/views/CalendarEditor.svelte', 'type="date"', 'type="date" pattern="[0-9]{1,2}"', /R11.*CalendarEditor.*pattern/],
  ['a dynamic calendar input type', 'src/views/CalendarBrowser.svelte', 'type="date"', 'type={kind}', /R11.*CalendarBrowser.*<input>/],
  ['a text field in the Lunch selector', 'src/views/LunchDetail.svelte', '</script>', '</script><input type="text" />', /R11.*LunchDetail.*<input>/],
  ['a number field beside the Health delay', 'src/views/HealthDetail.svelte', '</script>', '</script><input type="number" />', /R11.*HealthDetail.*<input>/],
  ['a viewer Board studio import', 'src/views/BoardDetail.svelte', "import.meta.env.VITE_PANEL_CONTROLS === '1' && next", 'next', /R11.*untraced component Studio/],
  ['a viewer countdown editor import', 'src/views/CountdownSettings.svelte', "import.meta.env.VITE_PANEL_CONTROLS !== '1' || !active", '!active', /R11.*untraced component CountdownEditor/],
  ['a changed Board studio import', 'src/views/BoardDetail.svelte', "void import('./BoardStudio.svelte')", "void import('./Other.svelte')", /R11.*untraced component Studio/],
  ['a Board studio outside its read gate', 'src/views/BoardDetail.svelte', 'ask && first && Studio', 'ask && Studio', /R11.*untraced component Studio/],
  ['a dynamic board cursor asset', 'src/views/BoardDraw.svelte', 'style:left=', 'style:background=', /R11.*BoardDraw.*StyleDirective/],
  ['a changed countdown editor import', 'src/views/CountdownSettings.svelte', "await import('./CountdownEditor.svelte')", "await import('./Other.svelte')", /R11.*untraced component CountdownEditor/],
  ['a countdown editor without permission', 'src/views/CountdownSettings.svelte', '!active || !allowed || opening', '!active || opening', /R11.*untraced component CountdownEditor/],
  ['a countdown editor that sends before the session has answered', 'src/views/CountdownSettings.svelte', 'paused={!active || !allowed}', 'paused={!active}', /R11.*untraced component CountdownEditor/],
  ['a calendar event with a dynamic background', 'src/views/CalendarBrowser.svelte', 'style:inset={choice.inset}', 'style:background={choice.inset}', /R11.*CalendarBrowser.*StyleDirective/],
  ['a line of the time with a dynamic picture', 'src/views/CalendarBrowser.svelte', 'style:top={page.now}', 'style:background-image={page.now}', /R11.*CalendarBrowser.*StyleDirective/],
  ['an arbitrary countdown caption color', 'src/views/CountdownWords.svelte', 'style:--time={style?.color}', 'style:color={title}', /R11.*CountdownWords.*StyleDirective/],
  ['a changed garage preview import', 'src/views/AccessDetail.svelte', "void import('./CameraDetail.svelte')", "void import('./Other.svelte')", /R11.*untraced component CameraDetail/],
  ['a garage preview without an epoch', 'src/views/AccessDetail.svelte', '!!camera && !!epoch', '!!camera', /R11.*untraced component CameraDetail/],
  ['a changed board import', 'src/views/Detail.svelte', "void import('./BoardDetail.svelte')", "void import('./Other.svelte')", /R11.*untraced component BoardDetail/],
  ['a form on the Home card', 'src/views/GroupCard.svelte', '</button>', '<input /></button>', /R11.*GroupCard.*<input>/],
  ['a changed Photos import', 'src/views/Detail.svelte', "void import('./PhotoSettings.svelte')", "void import('./Other.svelte')", /R11.*untraced component PhotoSettings/],
  ['a form outside the editor', 'src/views/GroupCard.svelte', '</button>', '<input /></button>', /R11.*GroupCard.*<input>/],
  ['a direct image in the editor', 'src/views/PhotoSettings.svelte', '</header>', '<img src="/other.jpg" /></header>', /R11.*PhotoSettings.*<img>/],
  ['a changed access import', 'src/views/Detail.svelte', "void import('./AccessDetail.svelte')", "void import('./Other.svelte')", /R11.*untraced component AccessDetail/],
  ['a garage picture that stays with the opening session', 'src/views/Detail.svelte', 'group={homeGroup} epoch={$live.epoch} />', 'group={homeGroup} {epoch} />', /R11.*Detail.*live epoch/],
  ['photo settings that follow the live session', 'src/views/Detail.svelte', '<PhotoSettings {entries} keys={$photoKeys}', '<PhotoSettings {entries} keys={{ epoch: $live.epoch, back: false }}', /R11.*Detail.*live epoch/],
  ['an opening session that moves on', 'src/views/Home.svelte', 'const epoch = untrack(() => $live.epoch)\n', 'const epoch = $derived($live.epoch)\n', /R11.*Home.*live epoch/],
  ['a card action under the live session', 'src/views/PhotoSettings.svelte', 'photoSettings(keys.epoch, abort.signal, body)', 'photoSettings($live.epoch, abort.signal, body)', /R11.*PhotoSettings.*live epoch/],
  ['a lunch request under the live session', 'src/views/SchoolDetail.svelte', '$keys!.epoch', '$link.epoch!', /R11.*SchoolDetail.*live epoch/],
  ['a movie request under the live session', 'src/views/MovieDetail.svelte', '$keys.epoch', '$link!.epoch', /R11.*MovieDetail.*live epoch/],
  ['a door question under a later session', 'src/views/EntryControls.svelte', 'const armed = asked', 'const armed = request && { ...request, epoch: $live.epoch }', /R11.*EntryControls.*live epoch/],
  ['a door question confirmed after it has ended', 'src/views/EntryControls.svelte', 'const armed = asked', 'const armed = request', /R11.*EntryControls.*live epoch.*armed = asked/],
  ['a door question sent for its own session', 'src/views/EntryControls.svelte', 'send(armed, entry, $live.epoch,', 'send(armed, entry, armed.epoch,', /R11.*EntryControls.*live epoch/],
  ['a door question that no session ends', 'src/views/EntryControls.svelte', 'stands(request, entry, choice?.op, $live.epoch)', 'stands(request, entry, choice?.op, request.epoch)', /R11.*EntryControls.*live epoch/],
  ['a garage camera that outlives its session', 'src/views/AccessDetail.svelte', '{epoch} demand=', 'epoch={$live.epoch} demand=', /R11.*AccessDetail.*live epoch/],
  ['a changed camera import', 'src/views/Detail.svelte', "void import('./CameraDetail.svelte')", "void import('./Other.svelte')", /R11.*untraced component CameraDetail/],
  ['a changed school import', 'src/views/Detail.svelte', "void import('./SchoolDetail.svelte')", "void import('./Other.svelte')", /R11.*untraced component SchoolDetail/],
  ['a changed movie import', 'src/views/Detail.svelte', "void import('./MovieDetail.svelte')", "void import('./Other.svelte')", /R11.*untraced component MovieDetail/],
  ['a slider using an image', 'src/views/VolumeSlider.svelte', 'style:width=', 'style:background=', /R11.*VolumeSlider.*StyleDirective/],
  ['an arbitrary volume width', 'src/views/VolumeSlider.svelte', 'style:width="{shown}%"', 'style:width={player.label}', /R11.*VolumeSlider.*StyleDirective/],
  ['an arbitrary style on a slider', 'src/views/Slider.svelte', 'style:--at={at}', 'style:background={name}', /R11.*Slider.*StyleDirective/],
  ['a text field in a slider', 'src/views/Slider.svelte', 'type="range"', 'type="text"', /R11.*Slider.*<input>/],
  ['a text field among the keys', 'src/views/KeyRows.svelte', '<button type="button" class="chip" aria-expanded', '<input type="text"><button type="button" class="chip" aria-expanded', /R11.*KeyRows.*<input>/],
  ['an arbitrary style on a thermostat', 'src/views/ThermostatKeys.svelte', 'style:--now={share(entry.attributes.current_temperature)}', 'style:--now={entry.label}', /R11.*ThermostatKeys.*StyleDirective/],
  ['a thermostat that sends at every press', 'src/core/thermostat-control.ts', "send(zone, 'target') }, 1000)", "send(zone, 'target') }, 100)", /R12.*thermostat-control.*sub-second/],
  ['music controls in a viewer', 'src/views/NowPlaying.svelte', "import.meta.env.VITE_PANEL_CONTROLS === '1'", 'true', /R11.*MusicControls must mount/],
  ['speaker controls in a viewer', 'src/views/MusicGlance.svelte', "import.meta.env.VITE_PANEL_CONTROLS === '1' && acts}", 'acts}', /R11.*MusicGlance.*MusicTile must mount once/],
  ['speaker controls without a grant', 'src/views/MusicGlance.svelte', "acts = 'grants' in $live && Array.isArray($live.grants) && $live.grants.length > 0", 'acts = true', /R11.*MusicGlance.*MusicTile must mount once/],
  ['a changed speaker controls import', 'src/views/MusicGlance.svelte', "import MusicTile from './MusicTile.svelte'", "import MusicTile from './VolumeSlider.svelte'", /R11.*MusicGlance.*MusicTile must mount once/],
  ['speaker controls that no grant ends', 'src/views/MusicGlance.svelte', 'let acts = $state.raw(false)', 'let acts = $state.raw(true)', /R11.*MusicGlance.*MusicTile must mount once/],
  ['speaker code that sends without a touch', 'src/views/MusicTile.svelte', "const { homeMusic } = await import('../core/music-home.ts')", 'const homeMusic = sender', /R11.*MusicTile.*live launcher/],
  ['Music Assistant that opens by itself', 'src/views/MusicTile.svelte', "let preview = $state.raw('')", "let preview = $state.raw('')\n  assistant.set({ View: MusicAssistant, url: 'https://other.test/' })", /R11.*MusicLaunch.*only a tap/],
  ['Music Assistant that opens when its button appears', 'src/views/MusicLaunch.svelte', "onDestroy(() => { here = false })", "onDestroy(() => { here = false })\n  void open()", /R11.*MusicLaunch.*only a tap/],
  ['another page behind the launch', 'src/views/MusicLaunch.svelte', "await import('./MusicAssistant.svelte')", "await import('./Other.svelte')", /R11.*MusicLaunch.*only a tap/],
  ['Music Assistant at another address', 'src/views/MusicTile.svelte', 'address={launcher}', 'address={() => entry.label}', /R11.*MusicTile.*live launcher/],
  ['a launcher that is not asked for', 'src/views/MusicTile.svelte', 'code => code.launcher()', "() => 'https://other.test/'", /R11.*MusicTile.*live launcher/],
  ['a launcher from another session', 'src/core/music-sheet.ts', '!at || live() !== at ? undefined', '!at ? undefined', /R11.*MusicTile.*live launcher/],
  ['a launcher that Home makes up', 'src/core/music-home.ts', 'ready().address()', 'home', /R11.*MusicTile.*live launcher/],
  ['Music Assistant at another address from the sheet', 'src/views/MusicControls.svelte', 'address={() => $sheet.launcher}', 'address={() => entry.label}', /R11.*MusicControls.*live launcher/],
  ['an unchecked launcher', 'src/core/music-sheet.ts', 'launcher: launcherFor(raw, origin)', 'launcher: raw as string', /R11.*music-sheet.*address check/],
  ['another view in the Music Assistant layer', 'src/App.svelte', '<View {url} />', '<View url="https://other.test/" />', /R11.*untraced component View/],
  ...[
    ['with a different source', 'src={url}', 'src={document.title}'],
    ['with a hardcoded source', 'src={url}', 'src="https://other.test/"'],
    ['with a referrer', 'referrerpolicy="no-referrer"', 'referrerpolicy="origin"'],
    ['with top navigation', 'allow-forms"', 'allow-forms allow-top-navigation"'],
    ['with popups', 'allow-forms"', 'allow-forms allow-popups"'],
    ['without a sandbox', 'sandbox="allow-scripts allow-same-origin allow-forms"', ''],
    ['with an extra frame', '</iframe>', '</iframe><iframe></iframe>'],
  ].map(([label, before, after]) => [
    `a music frame ${label}`, 'src/views/MusicAssistant.svelte', before, after, /R11.*MusicAssistant.*<iframe>/,
  ]),
  ['a second camera image', 'src/views/CameraDetail.svelte', '</section>', '<img src={url} /></section>', /R11.*CameraDetail.*<img>/],
  ['a direct camera image', 'src/views/CameraDetail.svelte', 'src={url}', 'src="/camera.jpg"', /R11.*CameraDetail.*<img>/],
  ['camera video without an active still feed', 'src/views/CameraDetail.svelte', 'videoEnabled && frames && epoch', 'videoEnabled && epoch', /R11.*CameraDetail.*CameraVideo/],
  ['camera video without a selected camera or wall grant', 'src/views/CameraDetail.svelte', '(selected ? wanted(selected) : wallKeys)', 'true', /R11.*CameraDetail.*CameraVideo/],
  ['camera video with a direct URL', 'src/views/CameraVideo.svelte', 'muted playsinline', 'muted playsinline src="/camera.mp4"', /R11.*CameraVideo.*<video>/],
  ['camera video without muted inline playback', 'src/views/CameraVideo.svelte', 'muted playsinline', 'muted', /R11.*CameraVideo.*<video>/],
  ['a second camera video element', 'src/views/CameraVideo.svelte', '</video>', "</video><video bind:this={video} muted playsinline class:playing={phase === 'playing'} onvolumechange={() => muted = video.muted}></video>", /R11.*CameraVideo.*<video>/],
  ['a camera object URL from a different source', 'src/views/camera-video.ts', 'const source = new MediaSource()', 'const source = new Blob()', /R11.*camera-video.*one object URL/],
  ['a second camera object URL', 'src/views/camera-video.ts', 'url = URL.createObjectURL(source)', 'url = URL.createObjectURL(source)\n        URL.createObjectURL(source)', /R11.*camera-video.*one object URL/],
  ['a camera video set to a manual URL', 'src/views/camera-video.ts', 'video.src = url', 'video.src = "/camera.mp4"', /R11.*camera-video.*source must be set/],
  ['a camera video tag given a URL from the component script', 'src/views/CameraVideo.svelte', 'if (active)', 'video.setAttribute("src", "/camera.mp4")\n    if (active)', /R11.*camera-video.*source must be set/],
  ['a second photo', 'src/views/Photo.svelte', '</script>', '</script><img src={url} />', /R11.*Photo.*<img>/],
  ['an image path', 'src/views/Photo.svelte', 'src={url}', 'src="/other.jpg"', /R11.*Photo.*<img>/],
  ['a carousel glide that moves the layout', 'src/views/Carousel.svelte', 'track?.animate({ transform:', 'track?.animate({ left:', /R12.*Carousel.*Web Animation/],
  ['a carousel glide that repeats', 'src/views/Carousel.svelte', 'duration: still ? 0 : 280,', 'duration: still ? 0 : 280, iterations: 9,', /R12.*Carousel.*Web Animation/],
  ['a carousel glide that ignores reduced motion', 'src/views/Carousel.svelte', "globalThis.matchMedia('(prefers-reduced-motion: reduce)').matches", 'false', /R12.*Carousel.*Web Animation/],
  ['a sheet that moves the layout on its way out', 'src/views/sheet.ts', 'node.animate({ transform:', 'node.animate({ top:', /R12.*sheet\.ts.*Web Animation/],
  ['a sheet that leaves again and again', 'src/views/sheet.ts', "fill: 'forwards',", "fill: 'forwards', iterations: 9,", /R12.*sheet\.ts.*Web Animation/],
  ['a sheet that takes its time', 'src/views/sheet.ts', 'EXIT_MS = 280', 'EXIT_MS = 900', /R12.*sheet\.ts.*Web Animation/],
  ['a sheet that slides with reduced motion', 'src/views/sheet.ts', 'if (reduced() || document.hidden)', 'if (document.hidden)', /R12.*sheet\.ts.*Web Animation/],
  ['a sheet that waits for its motion alone', 'src/views/sheet.ts', '    setTimeout(end, LEFT_MS)\n', '', /R12.*missing coverage of sheet deadline/],
  ['a sheet deadline that can cut a late motion short', 'src/views/sheet.ts', 'LEFT_MS = 780', 'LEFT_MS = 400', /R12.*sheet\.ts.*LEFT_MS/],
  ['a sheet deadline that repeats', 'src/views/sheet.ts', 'setTimeout(end, LEFT_MS)', 'setInterval(end, LEFT_MS)', /R12.*sheet\.ts.*LEFT_MS/],
  ['a sheet that may close twice', 'src/views/sheet.ts', '      if (gone) return\n', '', /R12.*sheet\.ts.*LEFT_MS/],
  ['a second sheet motion', 'src/views/sheet.ts', '  return [\n    node.animate(', "  node.animate({ transform: ['none'] })\n  return [\n    node.animate(", /R12.*sheet\.ts.*Web Animation/],
  ['a history graph that carries a reference', 'src/views/History.svelte', '<path class="area"', '<path style="fill: url(#x)" class="area"', /R11.*History.*<path>/],
  ['a history mark placed by another value', 'src/views/History.svelte', 'style:left="{place}%"', 'style:background="{hour}"', /R11.*History.*StyleDirective/],
  ['a second carousel animation', 'src/views/Carousel.svelte', "  $effect(() => {", "  track?.animate({ transform: ['none'] })\n  $effect(() => {", /R12.*Carousel.*Web Animation/],
  ['a second carousel image', 'src/views/Carousel.svelte', '<span class="deck-none">', '<img src={url} alt="" /><span class="deck-none">', /R11.*Carousel.*<img>/],
  ['a direct carousel image', 'src/views/Carousel.svelte', '<img src={url}', '<img src={slide.src}', /R11.*Carousel.*<img>/],
  ['a carousel image from another source', 'src/views/Carousel.svelte', '$held.get(src)?.src', 'src', /R11.*Carousel.*<img>/],
  ['a carousel track that moves the layout', 'src/views/Carousel.svelte', 'style:transform="translateX({x * 100}%)"', 'style:left="{x * 100}%"', /R11.*Carousel.*StyleDirective/],
  ['a carousel slide with a dynamic background', 'src/views/Carousel.svelte', 'style:translate=', 'style:background=', /R11.*Carousel.*StyleDirective/],
  ['a replaced font', 'src/styles/kitchen.css', './Roboto.woff2', '/external.woff2', /R11.*kitchen.*font-face/],
  ['live video', 'src/views/Home.svelte', '</section>', '<video autoplay></video></section>', /R11.*Home\.svelte.*<video>/],
  ['refreshing stills and posters', 'src/views/GroupCard.svelte', '</button>', '<img src={poster}></button>', /R11.*GroupCard\.svelte.*<img>/],
  ['an embedded browser', 'src/views/Detail.svelte', '</h1>', '</h1><iframe src="/camera"></iframe>', /R11.*Detail\.svelte.*<iframe>/],
  ['a chart canvas', 'src/views/GroupCard.svelte', '</button>', '<canvas></canvas></button>', /R11.*GroupCard\.svelte.*<canvas>/],
  ['rendered Markdown HTML', 'src/views/GroupCard.svelte', '</button>', '{@html reading.value}</button>', /R11.*GroupCard\.svelte.*HtmlTag/],
  ['a retained popup', 'src/views/Home.svelte', '</section>', '<dialog open>Retained</dialog></section>', /R11.*Home\.svelte.*<dialog>/],
  ['a modal on every detail', 'src/views/Detail.svelte', "aria-modal={cctv ? 'true' : undefined}", 'aria-modal="true"', /R11.*Detail\.svelte.*aria-modal/],
  ['a modal outside cameras', 'src/views/Detail.svelte', "const cctv = $derived(homeGroup === 'cameras' && cameras.length > 0)", 'const cctv = true', /R11.*Detail\.svelte.*aria-modal/],
  ['an external font', 'src/styles/app.css', '', '@font-face { font-family: Custom; src: url(https://example.test/font.woff2); }', /R11.*app\.css.*font-face/],
  ['a CSS photo asset', 'src/styles/app.css', '', '.group { background-image: url(/camera.jpg) }', /R11.*app\.css.*asset/],
  ['an external entry resource', 'index.html', '</head>', '<link rel="stylesheet" href="//example.test/style.css"></head>', /R11.*index\.html.*<link>/],
  ['an external script import', 'src/views/Home.svelte', '</script>', 'import "https://example.test/camera.js"</script>', /R11.*Home\.svelte.*external.*import/],
  ['an auto-sized Home track', 'src/styles/kitchen.css', 'repeat(48, minmax(0, 1fr))', 'repeat(48, auto)', /R11.*kitchen\.css.*\.home.*grid-template-rows/],
  ['a dock link that leaves the panel', 'src/views/Dock.svelte', 'href={hrefFor(`rooms/${slug}`)}', "href={'https://rooms.example/' + slug}", /R11.*Dock.*link leaves the internal panel routes/],
  ['unregistered retained Home', 'src/App.svelte', 'load={ROUTE_MODULES.home}', 'load={other}', /R11.*App.svelte.*untraced ModuleSlot/],
  ['backdrop filtering in scoped CSS', 'src/views/Room.svelte', '</style>', 'section { -webkit-backdrop-filter: saturate(2); }</style>', /R12.*Room\.svelte.*backdrop-filter/],
  ['blur even in a custom property', 'src/styles/app.css', '', ':root { --effect: blur(8px) }', /R12.*app\.css.*blur/],
  ['layout transition', 'src/styles/app.css', '', '.card { transition: margin-left .15s, opacity .15s }', /R12.*app\.css.*margin-left/],
  ['layout animation', 'src/styles/app.css', '', '@keyframes grow { to { width: 100% } }', /R12.*app\.css.*keyframes.*width/],
  ['a fast recurring timer', 'src/shell/runtime.ts', '', 'window.setInterval(() => {}, 250)', /R12.*runtime\.ts.*250/],
  ['a faster room hold', 'src/views/room-gestures.ts', 'HOLD_MS = 500', 'HOLD_MS = 100', /R12.*room-gestures.*HOLD_MS/],
  ['a recurring room hold', 'src/views/room-gestures.ts', 'setTimeout(start.fire, HOLD_MS)', 'setInterval(start.fire, HOLD_MS)', /R12.*room-gestures.*HOLD_MS/],
  ['a room hold without a trusted press', 'src/views/room-gestures.ts', '!event.isTrusted || ', '', /R12.*room-gestures.*HOLD_MS/],
  ['an extra room hold', 'src/views/room-gestures.ts', 'timer = setTimeout(start.fire, HOLD_MS)', 'timer = setTimeout(start.fire, HOLD_MS)\n    timer = setTimeout(start.fire, HOLD_MS)', /R12.*room-gestures.*additional scheduling call/],
  ['a longer opening shield', 'src/core/opening.ts', 'OPENING_MS = 350', 'OPENING_MS = 351', /R12.*press-shield.*OPENING_MS/],
  ['an opening time that can change', 'src/core/opening.ts', 'export const OPENING_MS', 'export let OPENING_MS', /R12.*press-shield.*OPENING_MS/],
  ['an opening time from elsewhere', 'src/views/press-shield.ts', "from '../core/opening.ts'", "from '../core/other.ts'", /R12.*press-shield.*OPENING_MS/],
  ['another delay for the shield', 'src/views/press-shield.ts', 'setTimeout(end, OPENING_MS)', 'setTimeout(end, 200)', /R12.*press-shield.*200/],
  ['an extra opening shield timer', 'src/views/press-shield.ts', 'const timer = setTimeout(end, OPENING_MS)', 'const timer = setTimeout(end, OPENING_MS)\n  const timer = setTimeout(end, OPENING_MS)', /R12.*press-shield.*additional scheduling call/],
  ['a second fast timer beside the shield', 'src/views/press-shield.ts', 'let holders = 0', 'let holders = 0\nsetTimeout(() => {}, OPENING_MS)', /R12.*press-shield.*OPENING_MS/],
  ['a recurring opening shield', 'src/views/press-shield.ts', 'setTimeout(end, OPENING_MS)', 'setInterval(end, OPENING_MS)', /R12.*press-shield.*OPENING_MS/],
  ['a shield timer that is not cleared', 'src/views/press-shield.ts', 'clearTimeout(timer)', '', /R12.*press-shield.*OPENING_MS/],
  ['the shield timer in another function', 'src/views/press-shield.ts', 'export function coverOpening', 'export function coverAgain', /R12.*press-shield.*OPENING_MS/],
  ['a sheet that leaves its shield behind', 'src/views/sheet.ts', '      opened()\n', '', /R12.*press-shield.*OPENING_MS/],
  ['a second start of the shield', 'src/views/sheet.ts', 'const opened = coverOpening()', 'const opened = coverOpening()\n  coverOpening()', /R12.*press-shield.*OPENING_MS/],
  ['a shield started by another view', 'src/views/Room.svelte', "import { sheet } from './sheet.ts'", "import { sheet } from './sheet.ts'\n  import { coverOpening } from './press-shield.ts'\n  coverOpening()", /R12.*press-shield.*OPENING_MS/],
  ['a faster camera watchdog', 'src/views/camera-video.ts', 'playbackTimeout = 8000', 'playbackTimeout = 200', /R12.*camera-video.*playbackTimeout/],
  ['camera sound without a tap', 'src/views/CameraVideo.svelte', '() => muted = video.muted', '() => video.muted = false', /R11.*CameraVideo.*<video>/],
  ['an immediate camera restart', 'src/views/camera-video.ts', 'RETRY_MS = [2000,', 'RETRY_MS = [200,', /R12.*camera-video.*RETRY_MS/],
  ['camera restarts that never slow down', 'src/views/camera-video.ts', 'Math.min(tries++, Array.isArray(target) ? 3 : 2)', 'Math.min(tries++, 0)', /R12.*camera-video.*RETRY_MS/],
  ['camera waits that start over at once', 'src/views/camera-video.ts', 'STEADY_MS = 60_000', 'STEADY_MS = 1000', /R12.*camera-video.*RETRY_MS/],
  ['a camera restart over a stream still open', 'src/views/camera-video.ts', "      attempt.abort()\n      if (performance", '      if (performance', /R12.*camera-video.*RETRY_MS/],
  ['camera waits that can change', 'src/views/camera-video.ts', 'const RETRY_MS', 'let RETRY_MS', /R12.*camera-video.*RETRY_MS/],
  ['an extra camera recovery timer', 'src/views/camera-video.ts', 'timer = setTimeout(start, RETRY_MS[Math.min(tries++, Array.isArray(target) ? 3 : 2)])', "timer = setTimeout(start, RETRY_MS[Math.min(tries++, Array.isArray(target) ? 3 : 2)])\n      attempt.abort()\n      if (performance.now() - since >= STEADY_MS) tries = 0\n      timer = setTimeout(start, RETRY_MS[Math.min(tries++, Array.isArray(target) ? 3 : 2)])", /R12.*camera-video.*additional scheduling call/],
  ['a fast self-scheduling timeout', 'src/views/Home.svelte', '</script>', 'function poll() { setTimeout(poll, 200) }</script>', /R12.*Home\.svelte.*200/],
  ['a fast inline expression', 'src/views/Home.svelte', 'class="home"', 'class="home" data-clock={globalThis.setTimeout(tick, 20)}', /R12.*Home\.svelte.*20/],
  ['a fast timer nested in another scheduling call', 'src/views/Home.svelte', 'class="home"', 'class="home" data-clock={setTimeout(() => globalThis.setTimeout(tick, 20), 2000)}', /R12.*Home\.svelte.*20/],
  ['a faster movie rotation', 'src/core/movie-view.ts', 'GLANCE_MS = 15_000', 'GLANCE_MS = 200', /R12.*runtime\.ts.*clock/],
  ['a faster countdown', 'src/shell/runtime.ts', 'everySecond ? 1000', 'everySecond ? 100', /R12.*runtime\.ts.*clock/],
  ['an unconditional movie cadence', 'src/shell/runtime.ts', 'rotating ? GLANCE_MS', 'true ? GLANCE_MS', /R12.*runtime\.ts.*clock/],
  ['a faster clock cadence', 'src/shell/runtime.ts', 'GLANCE_MS : 60_000', 'GLANCE_MS : 100', /R12.*runtime\.ts.*clock/],
  ['a faster version poll', 'src/core/version.ts', 'pollMs: 300_000', 'pollMs: 500', /R12.*version\.ts.*pollMs/],
  ['an untraced Home loader', 'src/views/Home.svelte', "featureLoader('home.group')", 'featureLoader(dynamicId)', /R11.*Home\.svelte.*load/],
  ['the route no longer mounting Home', 'src/shell/registry.ts', 'home: ready(Home)', 'home: ready(Room)', /R11.*registry\.ts.*Home/],
  ['a loader bypassing the Home registration', 'src/shell/registry.ts', 'return FEATURE_MODULES[featureId]', "return FEATURE_MODULES['room.group']", /R11.*registry\.ts.*featureLoader/],
  ['an eager Home detail', 'src/views/Home.svelte', "let Detail = $state.raw<typeof import('./Detail.svelte').default>()", "import Detail from './Detail.svelte'", /R11.*Detail must load on demand/],
  ['a changed Home detail import', 'src/views/Home.svelte', "void import('./Detail.svelte')", "void import('./Other.svelte')", /R11.*untraced component Detail/],
  ['an unconditional Home detail load', 'src/views/Home.svelte', 'if (!opening) return', 'if (false) return', /R11.*untraced component Detail/],
  ['a delayed Home detail across sessions', 'src/views/Home.svelte', 'epoch !== $live.epoch', 'false', /R11.*untraced component Detail/],
  ['a removed Home detail branch', 'src/views/Home.svelte', '<Detail />', '<p>No detail</p>', /R11.*Detail\.svelte.*missing.*coverage/],
  ['a missing reachable card', 'src/views/GroupCard.svelte', null, null, /R11.*GroupCard\.svelte.*missing/],
  ['a missing stylesheet', 'src/styles/app.css', null, null, /R11.*app\.css.*missing/],
]

for (const [label, file, before, after, expected] of regressions) {
  test(`panel guardrails reject ${label}`, () => {
    const changed = new Map(sources)
    const original = changed.get(file)
    assert.ok(original, file)
    if (before === null) changed.delete(file)
    else if (before === '') changed.set(file, original + '\n' + after)
    else {
      assert.ok(original.includes(before), `mutation target drifted in ${file}`)
      changed.set(file, original.replace(before, after))
    }
    assert.match(inspectPanel(changed).violations.join('\n'), expected)
  })
}

test('panel guardrails reject missing source coverage', () => {
  const { violations } = inspectPanel(new Map())
  assert.match(violations.join('\n'), /R11.*index\.html.*missing/)
  assert.match(violations.join('\n'), /R12.*no.*timer/)
})

test('panel guardrails permit text, paint-only motion and one-second scheduling', () => {
  const changed = new Map(sources)
  const stylesheet = 'src/styles/app.css'
  const runtime = 'src/shell/runtime.ts'
  changed.set(stylesheet, changed.get(stylesheet) + `
    .label::after { content: "blur() url()"; transition: opacity 100ms }
    @keyframes fade { to { opacity: 0 } }
  `)
  changed.set(runtime, changed.get(runtime) + '\nsetInterval(() => {}, 1000)\n')
  assert.deepEqual(inspectPanel(changed).violations, [])
})
