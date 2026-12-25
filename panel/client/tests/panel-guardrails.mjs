import { posix as path } from 'node:path'
import postcss from 'postcss'
import { parse } from 'svelte/compiler'
import ts from 'typescript'

const ENTRY = 'index.html'
const MAIN = 'src/main.ts'
const APP = 'src/App.svelte'
const DOCK = 'src/views/Dock.svelte'
const HOME = 'src/views/Home.svelte'
const REGISTRY = 'src/shell/registry.ts'
const SLOT = 'src/shell/ModuleSlot.svelte'
const GROUP = 'src/views/GroupCard.svelte'
const ALARM = 'src/views/TimerAlarm.svelte'
const TIMER_DETAIL = 'src/views/TimerDetail.svelte'
const SCENES = 'src/views/CountdownWords.svelte'
const NOTICES = 'src/views/NoticeGlance.svelte'
const ICON = 'src/shell/Icon.svelte'
const PHOTO = 'src/views/Photo.svelte'
const PHOTO_CARD = 'src/views/PhotoGlance.svelte'
const CAROUSEL = 'src/views/Carousel.svelte'
const DETAIL = 'src/views/Detail.svelte'
const CAMERA = 'src/views/CameraDetail.svelte'
const CAMERA_VIDEO = 'src/views/CameraVideo.svelte'
const CAMERA_DRIVER = 'src/views/camera-video.ts'
const NOW_PLAYING = 'src/views/NowPlaying.svelte'
const MUSIC_CONTROLS = 'src/views/MusicControls.svelte'
const MUSIC_GLANCE = 'src/views/MusicGlance.svelte'
const MUSIC_TILE = 'src/views/MusicTile.svelte'
const MUSIC_LAUNCH = 'src/views/MusicLaunch.svelte'
const MUSIC_ASSISTANT = 'src/views/MusicAssistant.svelte'
const VOLUME = 'src/views/VolumeSlider.svelte'
const HISTORY = 'src/views/History.svelte'
const SLIDER = 'src/views/Slider.svelte'
const THERMOSTAT_KEYS = 'src/views/ThermostatKeys.svelte'
const SCHOOL = 'src/views/SchoolDetail.svelte'
const MOVIE = 'src/views/MovieDetail.svelte'
const MOVIE_GLANCE = 'src/views/MovieGlance.svelte'
const MOVIE_DISMISS = 'src/views/MovieDismiss.svelte'
const POSTER = 'src/views/Poster.svelte'
const BOARD_STUDIO = 'src/views/BoardStudio.svelte'
const ACCESS = 'src/views/AccessDetail.svelte'
const BOARD = 'src/views/BoardDetail.svelte'
const DRAW = 'src/views/BoardDraw.svelte'
const STUDIO = 'src/views/BoardStudio.svelte'
const COUNTDOWN_SETTINGS = 'src/views/CountdownSettings.svelte'
const COUNTDOWN_EDITOR = 'src/views/CountdownEditor.svelte'
const ROOM_GESTURES = 'src/views/room-gestures.ts'
const PRESS_SHIELD = 'src/views/press-shield.ts'
const OPENING = 'src/core/opening.ts'
const SHEET = 'src/views/sheet.ts'
const FIRST_READ = 'src/core/first-read.ts'
const timeGroup = "homeGroup==='timers'||homeGroup==='countdown'"
const photoEditors = new Set(['src/views/PhotoSettings.svelte', 'src/views/PhotoForm.svelte', 'src/views/FormField.svelte'])
const lazyDetails = new Map([
  ['CalendarAgenda', { file: 'src/views/CalendarAgenda.svelte', condition: "homeGroup==='calendar'" }],
  ['NoticeDetail', { file: 'src/views/NoticeDetail.svelte', condition: "homeGroup==='notifications'" }],
  ['TimerDetail', { file: 'src/views/TimerDetail.svelte', condition: timeGroup }],
  ['CountdownDetail', { file: 'src/views/CountdownDetail.svelte', condition: timeGroup }],
  ['BoardDetail', { file: BOARD, condition: "homeGroup==='board'" }],
  ['WeatherDetail', { file: 'src/views/WeatherDetail.svelte', condition: "homeGroup==='weather'" }],
  ['HealthDetail', { file: 'src/views/HealthDetail.svelte', condition: "homeGroup==='health'" }],
  ['ClimateDetail', { file: 'src/views/ClimateDetail.svelte', condition: "homeGroup==='climate'" }],
  ['NowPlaying', { file: NOW_PLAYING, condition: "homeGroup==='music'||entries[0]?.kind==='media_player'" }],
  ['AccessDetail', { file: ACCESS, condition: "homeGroup==='garage'||homeGroup==='locks'" }],
  ['CameraDetail', { file: CAMERA, condition: "homeGroup==='cameras'" }],
  ['SchoolDetail', { file: SCHOOL, condition: "homeGroup==='lunch'||homeGroup==='schedule'" }],
  ['PhotoSettings', { file: 'src/views/PhotoSettings.svelte', condition: "homeGroup==='photos'&&import.meta.env.VITE_PANEL_CONTROLS==='1'" }],
  ['MovieDetail', { file: MOVIE, condition: "homeGroup==='movies'" }],
])
// Forms use only the controls owned by that editor. An input needs a
// literal type (or the default text type), never a resource or file picker.
const editorFields = new Map([
  ['src/views/CalendarBrowser.svelte', ['label', 'input:date']],
  ['src/views/CalendarEditor.svelte', ['label', 'input:text', 'input:date', 'input:time', 'textarea']],
  ['src/views/LunchDetail.svelte', ['fieldset', 'legend', 'label', 'input:checkbox']],
  ['src/views/HealthDetail.svelte', ['select', 'option']],
  [STUDIO, ['input:text', 'textarea']],
  [SLIDER, ['i', 'input:range']],
  // A long row of keys opens under its name.
  ['src/views/KeyRows.svelte', ['details', 'summary']],
  ['src/views/BoardLibrary.svelte', ['select', 'option']],
  ['src/views/FormField.svelte', ['textarea']],
  ['src/views/BoardSchedule.svelte', ['label', 'input:time', 'input:number']],
  [COUNTDOWN_EDITOR, ['label', 'input:range', 'input:text', 'input:datetime-local', 'input:color', 'textarea']],
])

function editorField(file, node, name) {
  const fields = editorFields.get(file)
  if (!fields) return false
  if (node.attributes.some(item => /^(?:src|formaction|form)$/i.test(item.name))) return false
  if (name !== 'input') return fields.includes(name)
  const type = attr(node, 'type')
  if (!node.attributes.some(item => item.name === 'type')) return fields.includes('input:text')
  return type.length === 1 && type[0].type === 'Text' && fields.includes(`input:${type[0].data}`)
}

// Match dynamic previews and volume percentages at their exact owners.
function previewStyle(file, owner, directive) {
  if (owner?.type !== 'RegularElement') return false
  if (owner.name === 'span' && classes(owner).includes('volume-fill')) {
    return file === VOLUME && directive === "style:width='{shown}%'"
  }
  // The place of a slider's handle, and of the temperature now behind it, as numbers the stylesheet reads.
  if (file === SLIDER && owner.name === 'div' && classes(owner).includes('slide')) {
    return ['style:--at={at}', 'style:--steps={steps?.length}'].includes(directive)
  }
  if (file === THERMOSTAT_KEYS && owner.name === 'div' && classes(owner).includes('target')) {
    return directive === 'style:--now={share(entry.attributes.current_temperature)}'
  }
  if (file === DRAW && owner.name === 'span' && classes(owner).includes('cursor')) {
    return directive === "style:left='{cursor%COLUMNS/COLUMNS*100}%'" ||
      directive === "style:top='{Math.floor(cursor/COLUMNS)/6*100}%'"
  }
  // The hours of a week, the place of an event among them with its lines of text, and the line of the time now.
  if (file === 'src/views/CalendarBrowser.svelte') {
    return (classes(owner).includes('week') && directive === 'style:--hours={page.hours.length}') ||
      (classes(owner).includes('entry') && directive === 'style:inset={choice.inset}') ||
      (classes(owner).includes('two') && directive === 'style:-webkit-line-clamp={linesOf(choice)}') ||
      (classes(owner).includes('now') && directive === 'style:top={page.now}')
  }
  // The carousel moves whole slides and their track, by transform and translate alone.
  if (file === CAROUSEL && owner.name === 'span') {
    return (classes(owner).includes('deck-track') && directive === "style:transform='translateX({x*100}%)'") ||
      (classes(owner).includes('deck-slide') && directive === "style:translate='{place(slide)*100}%'")
  }
  // Where a state began and ended in the day, an hour's name and the finger: fixed boxes placed once, not moved.
  // A state's color is a role of the theme, which the gateway names (test_history_view.py).
  if (file === HISTORY && owner.name === 'span') {
    return ["style:left='{left}%'", "style:width='{width}%'", "style:left='{place}%'", "style:background='{fill}'", "style:color='{ink}'",
      ...classes(owner).includes('finger') ? ["style:left='{touched}%'"] : []].includes(directive)
  }
  // How much of a timer is over: a bar drawn by transform alone.
  if ((file === ALARM || file === TIMER_DETAIL) && owner.name === 'span') {
    return directive === `style:transform='scaleX({${file === ALARM ? 'facts.' : ''}share})'`
  }
  // The place, sizes and colour kept with a countdown, and the largest size for a title of its length, as custom
  // properties the stylesheet reads.
  if (file === SCENES && owner.name === 'span' && classes(owner).includes('words')) {
    return ['style:--size={style?.size}', 'style:--title-size={style?.titleSize}', 'style:--y={style?.position}',
      'style:--title-y={style?.titlePosition}', 'style:--time={style?.color}', 'style:--most={most}'].includes(directive)
  }
  return false
}

const homeTemplates = new Set([
  ...editorFields.keys(), THERMOSTAT_KEYS, COUNTDOWN_SETTINGS, DRAW, DOCK, MOVIE_GLANCE, MOVIE_DISMISS, POSTER,
  ...photoEditors, HISTORY, HOME, PHOTO, PHOTO_CARD, CAROUSEL, NOTICES, CAMERA_VIDEO, GROUP, ALARM, SLOT, ICON, DETAIL,
  MUSIC_GLANCE, MUSIC_TILE, MUSIC_CONTROLS, MUSIC_LAUNCH, MUSIC_ASSISTANT, VOLUME,
  ...Array.from(lazyDetails.values(), ({ file }) => file), 'src/views/StatePane.svelte',
])
const CSS = 'src/styles/app.css'
const KITCHEN_CSS = 'src/styles/kitchen.css'
const RUNTIME = 'src/shell/runtime.ts'
const SESSION = 'src/core/session.ts'
const COMMANDS = 'src/core/commands.ts'
const VERSION = 'src/core/version.ts'
const TELEMETRY = 'src/core/telemetry.ts'

const plainElements = new Set('a article button dd div dl dt h1 h2 header main nav p path section span svg'.split(' '))
const editorElements = new Set([...plainElements, 'input', 'select', 'datalist', 'option', 'label', 'small', 'strong', 'fieldset', 'legend'])
const entryElements = new Set('!doctype html head meta title body script'.split(' '))
const uncheckedMarkup = new Set(['HtmlTag', 'SvelteElement', 'SvelteComponent', 'SpreadAttribute', 'AttachTag', 'UseDirective'])
const motionDirectives = new Set(['AnimateDirective', 'TransitionDirective'])
const schedulers = new Set(['setTimeout', 'setInterval', 'requestAnimationFrame', 'requestIdleCallback'])
const paintOnly = new Set(['transform', 'translate', 'scale', 'rotate', 'opacity', 'color', 'background-color', 'border-color', 'outline-color', 'fill', 'stroke'])
const cssStringsAndComments = /"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|\/\*[\s\S]*?\*\//g
const barHeight = /clamp\(\d+px,\s*\d+(?:\.\d+)?vh,\s*\d+px\)/.source
const frameRows = new RegExp(`^${barHeight}\\s+minmax\\(0,\\s*1fr\\)\\s+${barHeight}$`)
const homeTracks = /^repeat\(\d+,\s*minmax\(0,\s*1fr\)\)$/

function compact(text) {
  return text.replace(/\s+/g, '').replaceAll('"', "'")
}

function walkMarkup(node, visit, parents = []) {
  if (!node || typeof node !== 'object') return
  if (Array.isArray(node)) {
    for (const item of node) walkMarkup(item, visit, parents)
    return
  }
  if (node.type) visit(node, parents)
  const ancestors = node.type ? [...parents, node] : parents
  for (const [key, value] of Object.entries(node)) {
    if (key !== 'loc' && key !== 'metadata') walkMarkup(value, visit, ancestors)
  }
}

function attr(node, name) {
  const match = node.attributes?.find((attribute) => attribute.type === 'Attribute' && attribute.name === name)
  if (!match || match.value === true) return []
  return Array.isArray(match.value) ? match.value : [match.value]
}

function classes(node) {
  return attr(node, 'class').filter((part) => part.type === 'Text').flatMap((part) => part.data.trim().split(/\s+/))
}

function script(source, filename) {
  return ts.createSourceFile(filename, source, ts.ScriptTarget.Latest, true)
}

function variable(tree, name) {
  return tree?.statements?.filter(ts.isVariableStatement)
    .flatMap((statement) => [...statement.declarationList.declarations])
    .find((declaration) => ts.isIdentifier(declaration.name) && declaration.name.text === name)?.initializer
}

function property(object, name) {
  return object && ts.isObjectLiteralExpression(object)
    ? object.properties.find((member) => ts.isPropertyAssignment(member) && member.name.text === name)?.initializer
    : undefined
}

function defaultImports(tree, filename) {
  const imports = new Map()
  for (const statement of tree?.statements ?? []) {
    if (!ts.isImportDeclaration(statement) || !statement.importClause?.name) continue
    const specifier = statement.moduleSpecifier.text
    if (specifier?.startsWith('.')) {
      imports.set(statement.importClause.name.text, path.join(path.dirname(filename), specifier))
    }
  }
  return imports
}

function calleeName(expression) {
  if (ts.isIdentifier(expression)) return expression.text
  if (ts.isPropertyAccessExpression(expression)) return expression.name.text
  if (ts.isElementAccessExpression(expression) && ts.isStringLiteral(expression.argumentExpression)) {
    return expression.argumentExpression.text
  }
}

function numeric(node) {
  if (node && ts.isNumericLiteral(node)) return Number(node.text)
  return Number.NaN
}

function readComponents(files) {
  const components = new Map()
  for (const [file, source] of files) {
    if (file !== ENTRY && !file.endsWith('.svelte')) continue
    const ast = parse(source, { filename: file, modern: true })
    const scripts = [ast.instance, ast.module].filter(Boolean).map(({ content }) =>
      script(source.slice(content.start, content.end), file + '.ts'),
    )
    components.set(file, { ast, scripts, source })
  }
  return components
}

function usesRegistry(tree, file, name) {
  return tree?.statements.some((statement) => {
    if (!ts.isImportDeclaration(statement) || !statement.moduleSpecifier.text?.startsWith('.')) return false
    const bindings = statement.importClause?.namedBindings
    return path.join(path.dirname(file), statement.moduleSpecifier.text) === REGISTRY &&
      bindings && ts.isNamedImports(bindings) && bindings.elements.some((binding) =>
        !binding.isTypeOnly && binding.name.text === name && !binding.propertyName)
  })
}

// The theme picker brings the dresses of the palettes that have one (core/theme.ts `dressed`): plain
// stylesheets of this client, which the style rules below inspect like every other .css file.
const DRESSES = new Set(['../styles/glass.css', '../styles/christmas.css', '../styles/princess.css'])
const DRESS_STYLES = new Set([...DRESSES].map((name) => name.replace('../', 'src/')))
const dress = (node, file) => file === 'src/views/Theme.svelte' && ts.isImportDeclaration(node) && !node.importClause &&
  DRESSES.has(node.moduleSpecifier.text)

function inspectHomeImports(node, complain, file) {
  const staticImport = ts.isImportDeclaration(node) || ts.isExportDeclaration(node)
  const dynamicImport = ts.isCallExpression(node) && node.expression.kind === ts.SyntaxKind.ImportKeyword
  const specifier = staticImport ? node.moduleSpecifier : dynamicImport ? node.arguments[0] : undefined
  if (specifier && !dress(node, file) && (!ts.isStringLiteralLike(specifier) || /^(?:[a-z][\w+.-]*:|\/\/)/i.test(specifier.text) ||
      /\.(?:avif|css|gif|jpe?g|mp[34]|png|svg|web[mp]|woff2?)(?:[?#]|$)/i.test(specifier.text))) {
    complain('unsupported external, dynamic or asset import')
  }
  ts.forEachChild(node, (child) => inspectHomeImports(child, complain, file))
}

// Home loads the shared detail shell only for a visible, selected card.
// Trace both the guarded import and the component rendered on resolution.
function loadsHomeDetail(tree, parents) {
  const opening = variable(tree, 'opening')
  if (!opening || compact(opening.getText()) !== "$derived(shown&&!!$detail&&$route.kind==='home'&&ready)") return false
  const branches = parents.filter(parent => parent.type === 'IfBlock' && parents.includes(parent.consequent))
  if (branches.at(-2)?.test.name !== 'opening' || branches.at(-1)?.test.name !== 'Detail') return false
  return tree.statements.some(statement => {
    if (!ts.isExpressionStatement(statement) || !ts.isCallExpression(statement.expression) ||
        statement.expression.expression.getText() !== '$effect.pre') return false
    const effect = statement.expression.arguments[0]
    if (!effect || !ts.isArrowFunction(effect) || !ts.isBlock(effect.body)) return false
    const [guard, ...steps] = effect.body.statements
    return guard && compact(guard.getText()) === 'if(!opening)return' && steps.some(step =>
      ts.isExpressionStatement(step) && compact(step.getText()).startsWith(
        "voidimport('./Detail.svelte').then(module=>{if(!active)return") &&
      compact(step.getText()).includes('if(epoch!==$live.epoch)attempt+=1elseDetail=module.default}'))
  })
}

// Whatever acts belongs to the session it was opened in. A component may compare the live epoch
// with that one, and only these uses hand it on: reads at opening, and the camera wall or past
// readings, which the gateway checks again for each request.
const liveEpochs = new Map([
  [HOME, ['const epoch = untrack(() => $live.epoch)']],
  // The cameras and the garage follow the live session, so that their pictures come back after a lost connection.
  [DETAIL, ['<AccessDetail {entries} now={$now} group={homeGroup} epoch={$live.epoch} />',
    '<CameraDetail entries={cameras} epoch={$live.epoch} demand={cameraDemand(cameras, $live, $live.epoch, !$themeOpen)} />']],
  // A tap on a door or lock notes its session. The question ends as soon as the live one differs, and Confirm
  // sends only one that still stands, and on a new link only by a handle that is then refused.
  ['src/views/EntryControls.svelte', ['stands(request, entry, choice?.op, $live.epoch) ? request : null',
    'request = { item: entry, op, epoch: $live.epoch, invoke: action.invoke,', 'const armed = asked\n',
    'send(armed, entry, $live.epoch, choice?.action?.invoke)']],
  ['src/views/History.svelte', ['&& $live.requestedViewId === $live.viewId ? $live.epoch : null']],
  ['src/views/Diagnostics.svelte', ['${$live.epoch ?? ']],
  // Keys of an open sheet (core/first-read.ts). They are replaced with the session, never moved to the next one.
  ['src/views/SchoolDetail.svelte', ["=> cardRequest<LunchAccess>('lunch', $keys!.epoch, intent)\n"]],
  ['src/views/MovieDetail.svelte', ['movieRequests(cardRequest, $keys.epoch, () =>']],
])
function inspectEpochs(components, complain) {
  for (const [file, { source }] of components) {
    let rest = source
    for (const use of liveEpochs.get(file) ?? []) {
      if (rest.split(use).length !== 2) complain(file, `the live epoch must be used once as ${use.trim()}`)
      rest = rest.replace(use, '')
    }
    if (/(?<![!=]==\s*)\$\w+[!?]?\.epoch\b(?!\s*[!=]==)/.test(rest)) complain(file, 'only the camera wall and History may follow the live epoch')
  }
}

// Trace the optional, nested imports in their owning component. The garage
// preview reuses CameraDetail with the one selected camera and a live epoch.
function nestedView(file, node, parents, component) {
  const text = part => part ? compact(component.source.slice(part.start, part.end)) : ''
  const branches = parents.filter(parent => parent.type === 'IfBlock' && parents.includes(parent.consequent))
    .map(branch => text(branch.test))
  const method = name => component.scripts[0].statements.find(statement =>
    ts.isFunctionDeclaration(statement) && statement.name?.text === name)?.body?.statements ?? []
  // The picker mounts only while it is open. A saved palette with a dress (core/theme.ts) loads its file
  // at startup too, for the dress alone.
  if (file === APP && branches.slice(-2).join() === '$themeOpen,Theme') {
    const source = component.scripts[0].statements
    if (source.some(step => ts.isExpressionStatement(step) && compact(step.getText()).startsWith(
      "$effect(()=>{if(!($themeOpen||dressed(theme.get().palette))||Theme)returnletactive=truethemeFailed=falsevoidimport('./views/Theme.svelte').then(module=>{if(active)Theme=module.default}",
    ))) return 'src/views/Theme.svelte'
  }
  if (file === APP && branches.at(-1) === '$arrange.on&&ArrangeBar') {
    const source = component.scripts[0].statements
    if (source.some(step => ts.isExpressionStatement(step) && compact(step.getText()).startsWith(
      "$effect(()=>{if($arrange.on&&!ArrangeBar)voidimport('./views/ArrangeBar.svelte').then(module=>ArrangeBar=module.default,",
    ))) return 'src/views/ArrangeBar.svelte'
  }
  if (file === GROUP && branches.at(-1) === 'ticking&&timers&&TimerAlarm') {
    const source = component.scripts[0].statements
    if (source.some(step => ts.isExpressionStatement(step) && compact(step.getText()).startsWith(
      "$effect(()=>{if(ticking&&!TimerAlarm)voidimport('./TimerAlarm.svelte').then(module=>TimerAlarm=module.default,",
    ))) return ALARM
  }
  // Dismissing loads on a touch of the cross, which only a display with grants has.
  if (file === MOVIE_GLANCE && branches.at(-1) === "import.meta.env.VITE_PANEL_CONTROLS==='1'&&may&&Dismiss&&asking") {
    const value = name => compact(variable(component.scripts[0], name)?.getText() ?? '')
    if (value('may') === '$derived(room>2&&$homeActs)' &&
        value('asking') === '$derived(rows.find(row=>name(row)===asked))' && method('ask').some(step => compact(step.getText()).startsWith(
      "voidimport('./MovieDismiss.svelte').then(module=>Dismiss=module.default,"))) return MOVIE_DISMISS
  }
  // Music Assistant covers the page. Only its launch button hands over the view and the address.
  if (file === APP && branches.at(-1) === '$assistant' && text(node) === '<View{url}/>' &&
      parents.some(parent => parent.type === 'Fragment' &&
        parent.nodes.some(item => item.type === 'ConstTag' && text(item) === '{@const{View,url}=$assistant}'))) return MUSIC_ASSISTANT
  if (file === ACCESS && branches.slice(-2).join() === 'camera,CameraDetail') {
    const source = component.scripts[0].statements
    if (compact(variable(component.scripts[0], 'watching')?.getText() ?? '') === '$derived(!!camera&&!!epoch)' &&
        source.some(step => ts.isExpressionStatement(step) && compact(step.getText()).startsWith(
          "$effect(()=>{if(!watching||untrack(()=>CameraDetail))returncameraFailed=falsevoidimport('./CameraDetail.svelte').then(module=>CameraDetail=module.default,",
        )) &&
        text(node) === '<CameraDetailinlineentries={[camera]}{epoch}demand={cameraDemand([camera],$live,epoch,!$themeOpen)}/>') return CAMERA
  }
  if (file === BOARD && branches.at(-1) === "import.meta.env.VITE_PANEL_CONTROLS==='1'&&ask&&first&&Studio") {
    if (method('choose').some(step => ts.isIfStatement(step) &&
        compact(step.expression.getText()) === "import.meta.env.VITE_PANEL_CONTROLS==='1'&&next&&!Studio" &&
        compact(step.thenStatement.getText()).startsWith("voidimport('./BoardStudio.svelte').then(module=>Studio=module.default,"))) return STUDIO
  }
  // The editor opens with a permission and an answer. It outlives its session, and is paused without them.
  if (file === COUNTDOWN_SETTINGS && branches.at(-1) === 'managing&&CountdownEditor&&reading' &&
      compact(component.source).includes('{channel}paused={!active||!allowed}when=')) {
    const steps = method('open')
    if (steps[0] && compact(steps[0].getText()) === "if(import.meta.env.VITE_PANEL_CONTROLS!=='1'||!active||!allowed||opening)return" &&
        steps.some(step => ts.isTryStatement(step) && step.tryBlock.statements.some(item =>
          ts.isExpressionStatement(item) && compact(item.getText()) === "CountdownEditor=(awaitimport('./CountdownEditor.svelte')).default"))) return COUNTDOWN_EDITOR
  }
}

// Timers and Countdown share a branch. Trace each import directly inside
// the required onMount condition, including the second statement.
function loadsDetail(tree, name, condition) {
  return tree?.statements.some((statement) => {
    if (!ts.isExpressionStatement(statement) || !ts.isCallExpression(statement.expression) ||
        statement.expression.expression.getText() !== 'onMount') return false
    const mount = statement.expression.arguments[0]
    if (!mount || !ts.isArrowFunction(mount) || !ts.isBlock(mount.body)) return false
    return mount.body.statements.some((branch) =>
      ts.isIfStatement(branch) && compact(branch.expression.getText()) === condition &&
      ts.isBlock(branch.thenStatement) && branch.thenStatement.statements.some((item) =>
        ts.isExpressionStatement(item) && compact(item.getText()).startsWith(
          `voidimport('./${name}.svelte').then(module=>${name}=module.default,`)))
  })
}

function inspectCameraVideoSource(driver, component, complain) {
  if (!driver) {
    complain(CAMERA_DRIVER, 'missing camera video source coverage')
    return
  }
  const urls = []
  const writes = []
  function visit(file, node) {
    if (ts.isCallExpression(node)) {
      const method = calleeName(node.expression)
      if (method === 'createObjectURL') urls.push({ file, node })
      if (['setAttribute', 'setAttributeNS'].includes(method) && node.arguments.some((argument) =>
        ts.isStringLiteralLike(argument) && /^src(?:object)?$/i.test(argument.text))) writes.push(node)
    }
    if (ts.isBinaryExpression(node) && ['src', 'srcObject'].includes(calleeName(node.left)) &&
        node.operatorToken.kind >= ts.SyntaxKind.FirstAssignment &&
        node.operatorToken.kind <= ts.SyntaxKind.LastAssignment) writes.push(node)
    ts.forEachChild(node, (child) => visit(file, child))
  }

  visit(CAMERA_DRIVER, driver)
  for (const tree of component?.scripts ?? []) visit(CAMERA_VIDEO, tree)
  // The MediaSource declaration, URL creation and video attachment stay in one block.
  const creation = urls[0]
  const assignment = creation?.node.parent
  const statement = assignment?.parent
  const block = statement?.parent
  const statements = block && ts.isBlock(block) ? block.statements : []
  const index = statements.indexOf(statement)
  const mediaSource = index > 0 && statements.slice(0, index).some((prior) => ts.isVariableStatement(prior) &&
    (prior.declarationList.flags & ts.NodeFlags.Const) && prior.declarationList.declarations.some((declaration) =>
      compact(declaration.getText()) === 'source=newMediaSource()'))
  if (urls.length !== 1 || creation.file !== CAMERA_DRIVER || !mediaSource ||
      compact(assignment.getText()) !== 'url=URL.createObjectURL(source)') {
    complain(CAMERA_DRIVER, 'camera video must create one object URL from its MediaSource')
  }
  const attachment = index >= 0 ? statements[index + 1] : undefined
  if (writes.length !== 1 || !attachment || writes[0].parent !== attachment ||
      compact(writes[0].getText()) !== 'video.src=url') {
    complain(CAMERA_DRIVER, 'camera video source must be set only to the MediaSource object URL')
  }
  inspectHomeImports(driver, (message) => complain(CAMERA_DRIVER, message))
}

// Exactly one cross-origin surface: Music Assistant, over the whole page beside its
// Back bar. The gateway pins frame-src. Forms are needed to sign in and to edit
// there. No popups, top navigation, modals, downloads or referrer.
function musicFrame(component, node, parents) {
  const section = parents.findLast(parent => parent.type === 'RegularElement')
  const { source } = component
  return section?.name === 'section' && component.ast.fragment.nodes.includes(section) && section.fragment.nodes.includes(node) &&
    source.slice(node.start, node.end) ===
      '<iframe title="Music Assistant" sandbox="allow-scripts allow-same-origin allow-forms" referrerpolicy="no-referrer" src={url}></iframe>'
}

// The speaker's controls on Home. Only the controls build has them, and only a display with grants draws them.
function speakerControls(node, parents, component) {
  const gate = parents.findLast(parent => parent.type === 'IfBlock')
  const steps = component.scripts[0].statements.filter(ts.isExpressionStatement).map(step => compact(step.getText()))
  return !!gate && parents.includes(gate.consequent) &&
    compact(component.source.slice(gate.test.start, gate.test.end)) === "import.meta.env.VITE_PANEL_CONTROLS==='1'&&acts" &&
    component.source.match(/\bacts = /g)?.length === 2 &&
    compact(variable(component.scripts[0], 'acts')?.getText() ?? '') === '$state.raw(false)' &&
    steps.some(step => step.startsWith("$effect.pre(()=>{if(import.meta.env.VITE_PANEL_CONTROLS==='1'&&") &&
      step.includes("acts='grants'in$live&&Array.isArray($live.grants)&&$live.grants.length>0"))
}

// The address in that frame starts as the launcher the gateway sent on a live read.
// It opens on a tap of the one launch button, and nothing else can fill the layer.
function inspectMusicLaunch(components, scripts, complain) {
  const text = file => compact(components.get(file)?.source ?? '')
  const all = [...[...components].map(([file, { source }]) => [file, source]),
    ...[...scripts].map(([file, tree]) => [file, tree.getFullText()])]
  const opened = all.flatMap(([file, source]) =>
    [...compact(source).matchAll(/assistant\.set\((?!null\))/g)].map(() => file))
  if (opened.join() !== MUSIC_LAUNCH ||
      !text(MUSIC_LAUNCH).includes('aria-busy={opening}onpointerdown={wake}onclick={open}>') ||
      // Named twice: where it is written and on the button. Nothing else can call it.
      components.get(MUSIC_LAUNCH).source.match(/\bopen\b/g)?.length !== 2 ||
      !text(MUSIC_LAUNCH).includes("asyncfunctionopen(){if(opening)return") ||
      !text(MUSIC_LAUNCH).includes("const{default:View}=awaitimport('./MusicAssistant.svelte')consturl=awaitaddress()if(here&&url)assistant.set({View,url})")) {
    complain(MUSIC_LAUNCH, 'only a tap on the launch button may open Music Assistant')
  }
  // The Music sheet has the launcher of its last read. The Home card asks for it with the tap.
  const code = file => compact(scripts.get(file)?.getFullText() ?? '')
  for (const [file, mount, live] of [
    [MUSIC_CONTROLS, 'address={()=>$sheet.launcher}', true],
    [MUSIC_TILE, 'address={launcher}wake={touch.wake}', components.get(MUSIC_TILE)?.source.match(/\blauncher\b/g)?.length === 3 &&
      text(MUSIC_TILE).includes('constlauncher=()=>touch.press(code=>code.launcher(),here())') &&
      text(MUSIC_TILE).includes("const{homeMusic}=awaitimport('../core/music-home.ts')") &&
      code('src/core/music-home.ts').includes('launcher:()=>ready().address(),') &&
      code('src/core/music-sheet.ts').includes('return!at||live()!==at?undefined:model.get().launcher}')],
  ]) {
    const mounts = [...text(file).matchAll(/<MusicLaunch((?:=>|[^>])*)\/>/g)].map(match => match[1])
    if (mounts.join() !== mount || !live) complain(file, 'the launch must take the live launcher of this display')
  }
  const model = compact(scripts.get('src/core/music-sheet.ts')?.getFullText() ?? '')
  if (model.split('launcher:').length !== 3 || !model.includes('const{players,launcher:raw}=reply') ||
      !model.includes('launcher:launcherFor(raw,origin)')) {
    complain('src/core/music-sheet.ts', 'the launcher must pass its address check')
  }
}

function inspectHome(files, components, scripts, report) {
  const complain = (file, message) => report('R11', file, message)
  const visited = new Set()
  const lanes = []
  let elements = 0
  let entryScripts = 0
  let slotViews = 0
  let appSlots = 0
  let homeSlots = 0
  let videoSlots = 0
  let musicSlots = 0
  let musicTiles = 0
  let musicFrames = 0

  const registry = scripts.get(REGISTRY)
  const ready = variable(registry, 'ready')
  const resolve = ready && ts.isArrowFunction(ready) && ts.isArrowFunction(ready.body) && ready.body.body
  if (!resolve || !ts.isCallExpression(resolve) || resolve.expression.getText() !== 'Promise.resolve' ||
      property(resolve.arguments[0], 'default')?.getText() !== ready.parameters[0]?.name.getText()) {
    complain(REGISTRY, 'ready must resolve the registered component')
  }
  const featureLoader = registry?.statements.find((node) => ts.isFunctionDeclaration(node) && node.name?.text === 'featureLoader')
  const lookup = featureLoader?.body?.statements.find(ts.isReturnStatement)?.expression
  const featureId = featureLoader?.parameters[0]?.name.getText()
  if (!featureId || !lookup || !ts.isBinaryExpression(lookup) || lookup.operatorToken.kind !== ts.SyntaxKind.QuestionQuestionToken ||
      compact(lookup.left.getText()) !== `FEATURE_MODULES[${featureId}]`) {
    complain(REGISTRY, 'featureLoader must use the registered feature ID')
  }

  function mounted(file, entry, expected) {
    const init = property(variable(scripts.get(file), entry), expected.key)
    const argument = init && ts.isCallExpression(init) ? init.arguments[0] : undefined
    const imported = argument && defaultImports(scripts.get(file), file).get(argument.getText())
    if (!argument || init.expression.getText() !== 'ready' || init.arguments.length !== 1 || imported !== expected.file) {
      complain(file, `${entry}.${expected.key} must resolve to ${expected.file}`)
      return
    }
    visit(imported)
  }

  function inspectSlot(file, node, parents, component) {
    const load = attr(node, 'load')
    const value = load.length === 1 ? load[0].expression : undefined
    const expression = value && compact(component.source.slice(value.start, value.end))
    if (file === APP && expression === 'ROUTE_MODULES[$route.kind]' && usesRegistry(component.scripts[0], file, 'ROUTE_MODULES')) {
      appSlots += 1
    } else if (file === APP && expression === 'ROUTE_MODULES.home' && usesRegistry(component.scripts[0], file, 'ROUTE_MODULES')) {
      homeSlots += 1
      mounted(REGISTRY, 'ROUTE_MODULES', { key: 'home', file: HOME })
    } else if (file === HOME && expression === 'load') {
      const parent = parents.findLast((ancestor) => ancestor.type === 'RegularElement')
      const lane = parents.findLast((ancestor) => ancestor.type === 'RegularElement' &&
        classes(ancestor).some((name) => ['wide', 'keep', 'free'].includes(name)))
      if (!parent || !classes(parent).includes('place') || !lane) complain(file, 'Home slot has no fixed place and lane')
      else lanes.push(classes(lane).find((name) => ['wide', 'keep', 'free'].includes(name)))
      const loader = variable(component.scripts[0], 'load')
      if (!loader || compact(loader.getText()) !== "featureLoader('home.group')" ||
          !usesRegistry(component.scripts[0], file, 'featureLoader')) {
        complain(file, 'Home slot load must resolve a registered home.group feature')
      } else {
        mounted(REGISTRY, 'FEATURE_MODULES', { key: 'home.group', file: GROUP })
      }
    } else {
      complain(file, 'untraced ModuleSlot load')
    }
  }

  function visit(file) {
    if (visited.has(file)) return
    const component = components.get(file)
    if (!component) {
      complain(file, 'missing reachable template')
      return
    }
    visited.add(file)
    let photos = 0
    let videos = 0
    const imports = defaultImports(component.scripts[0], file)
    for (const tree of component.scripts) inspectHomeImports(tree, (message) => complain(file, message), file)
    walkMarkup(component.ast.fragment, (node, parents) => {
      if (uncheckedMarkup.has(node.type)) complain(file, `unsupported ${node.type}`)
      if (node.type === 'RegularElement') {
        elements += 1
        const name = node.name.toLowerCase()
        const allowed = file === ENTRY ? entryElements : photoEditors.has(file) ? editorElements : plainElements
        const frame = (file === PHOTO || file === CAMERA) &&
          name === 'img' && ++photos === 1 &&
          attr(node, 'src').length === 1 && attr(node, 'src')[0].expression?.name === 'url' &&
          node.attributes.every((item) => ['class', 'src', 'alt', 'decoding', 'onerror'].includes(item.name))
        // One image per slide, a decoded one that the picture store holds. It is not draggable,
        // so a finger moves the slide.
        const slide = file === CAROUSEL && name === 'img' && ++photos === 1 && component.source.includes('{@const url = print(slide)}') &&
          compact(variable(component.scripts[0], 'print')?.getText() ?? '').endsWith("=>src?$held.get(src)?.src:''") &&
          compact(component.source.slice(node.start, node.end)) === "<imgsrc={url}alt=''decoding='sync'draggable='false'/>"
        // One poster, from an object URL that the poster store holds, by its approved revision.
        const poster = file === POSTER && name === 'img' && ++photos === 1 &&
          compact(variable(component.scripts[0], 'src')?.getText() ?? '') === '$derived(revision&&$held.get(revision)?.src)' &&
          compact(component.source.slice(node.start, node.end)) === "<imgclass='art'{src}alt=''decoding='sync'draggable='false'/>"
        // The logo of a rating, from the gateway's own build: the path is fixed here, and the gateway names the score.
        const logo = file === MOVIE && name === 'img' && ++photos === 1 &&
          compact(component.source.slice(node.start, node.end)) === "<imgsrc='./assets/rating/{logo}'alt={label}/>"
        // The small picture of a ready drawing. The gateway draws it, and it comes inside the answer.
        const drawing = file === BOARD_STUDIO && name === 'img' && ++photos === 1 &&
          component.source.includes('{#each list?.pictures as [name, frame, image] (name)}') &&
          compact(component.source.slice(node.start, node.end)) === "<imgsrc={image}alt=''/>"
        // Allow only the source-less video controlled by the camera driver.
        const video = file === CAMERA_VIDEO && name === 'video' && ++videos === 1 &&
          component.source.slice(node.start, node.end) ===
            "<video bind:this={video} muted playsinline class:playing={phase === 'playing'} onvolumechange={() => muted = video.muted}></video>"
        const assistant = file === MUSIC_ASSISTANT && name === 'iframe' && ++musicFrames === 1 &&
          musicFrame(component, node, parents)
        if (!frame && !slide && !poster && !logo && !drawing && !video && !assistant && !allowed.has(name) && !editorField(file, node, name)) complain(file, `unsupported <${name}>`)
        // The gateway draws a graph from the readings. It is a path of a class, never an asset.
        const drawn = file === HISTORY && node.attributes.every(({ type, name: of }) => type === 'Attribute' &&
          (name === 'path' ? ['class', 'd'] : ['viewBox', 'preserveAspectRatio', 'aria-hidden']).includes(of))
        if ((name === 'svg' || name === 'path') && file !== ICON && !drawn) complain(file, `unsupported <${name}> outside the icon component`)
        if (file === ENTRY && name === 'script') {
          const src = attr(node, 'src')
          if (src.length !== 1 || src[0].data !== '/src/main.ts' || attr(node, 'type')[0]?.data !== 'module' ||
              node.attributes.some((attribute) => !['src', 'type'].includes(attribute.name)) ||
              node.fragment.nodes.some((child) => child.type !== 'Text' || child.data.trim())) {
            complain(file, 'entry script must load only /src/main.ts')
          } else entryScripts += 1
        }
        if (name === 'a') {
          const href = attr(node, 'href')
          const expression = href[0]?.expression
          const internal = href.length === 1 && (href[0].data?.startsWith('#') ||
            ((file === APP || file === DOCK) && expression?.type === 'CallExpression' && expression.callee.name === 'hrefFor'))
          if (!internal) complain(file, 'link leaves the internal panel routes')
        }
      }
      if (node.type === 'Attribute' && /^(?:style|popover|popovertarget|aria-modal|http-equiv|srcset|poster)$/i.test(node.name)) {
        const owner = parents.at(-1)
        const cameraDialog = file === DETAIL && owner?.type === 'RegularElement' &&
          classes(owner).includes('detail') && attr(owner, 'role')[0]?.data === 'dialog' &&
          compact(component.source.slice(node.start, node.end)) === "aria-modal={cctv?'true':undefined}" &&
          compact(variable(component.scripts[0], 'cctv')?.getText() ?? '') === "$derived(homeGroup==='cameras'&&cameras.length>0)"
        if (!cameraDialog) complain(file, `unsupported ${node.name} attribute`)
      }
      if (node.type === 'SvelteHead' || (node.type === 'StyleDirective' &&
          !previewStyle(file, parents.at(-1), compact(component.source.slice(node.start, node.end))))) {
        complain(file, `unsupported ${node.type}`)
      }
      if (node.type === 'Component') {
        const imported = imports.get(node.name)
        const lazyDetail = file === DETAIL ? lazyDetails.get(node.name) : undefined
        if ((file === APP && node.name === 'Theme') || (file === BOARD && node.name === 'Studio') || (file === COUNTDOWN_SETTINGS && node.name === 'CountdownEditor') ||
            (file === GROUP && node.name === 'TimerAlarm') ||
            (file === APP && (node.name === 'View' || node.name === 'ArrangeBar')) ||
            (file === MOVIE_GLANCE && node.name === 'Dismiss') || (file === ACCESS && node.name === 'CameraDetail')) {
          const target = nestedView(file, node, parents, component)
          if (imported) complain(file, `${node.name} must load on demand`)
          else if (target) visit(target)
          else complain(file, `untraced component ${node.name}`)
        } else if (file === HOME && node.name === 'Detail') {
          if (imported) complain(file, 'Detail must load on demand')
          else if (loadsHomeDetail(component.scripts[0], parents)) visit(DETAIL)
          else complain(file, 'untraced component Detail')
        } else if (lazyDetail && imported) {
          complain(file, `${node.name} must load on demand`)
        } else if (imported?.endsWith('.svelte')) {
          visit(imported)
          if (imported === SLOT) inspectSlot(file, node, parents, component)
          if (imported === MUSIC_TILE || (file === MUSIC_GLANCE && node.name === 'MusicTile')) {
            if (file === MUSIC_GLANCE && imported === MUSIC_TILE && musicTiles === 0 && speakerControls(node, parents, component)) musicTiles += 1
            else complain(file, 'MusicTile must mount once, in the controls build and for a display with grants')
          }
          if (imported === MUSIC_CONTROLS) {
            const gate = parents.findLast(parent => parent.type === 'IfBlock')
            if (file === NOW_PLAYING && gate?.consequent.nodes.includes(node) &&
                compact(component.source.slice(gate.test.start, gate.test.end)) === "import.meta.env.VITE_PANEL_CONTROLS==='1'" &&
                musicSlots === 0) musicSlots += 1
            else complain(file, 'MusicControls must mount once in the controls-only music detail')
          }
          if (imported === CAMERA_VIDEO) {
            const wall = parents.findLast((parent) => parent.type === 'RegularElement')
            const branch = parents.findLast((parent) => parent.type === 'IfBlock')
            if (file === CAMERA && wall && classes(wall).includes('camera-wall') && wall.fragment.nodes.includes(branch) &&
                branch?.consequent.nodes.includes(node) &&
                compact(component.source.slice(branch.test.start, branch.test.end)) === 'videoEnabled&&frames&&epoch&&(selected?wanted(selected):wallKeys)' &&
                compact(component.source.slice(node.start, node.end)) === '<CameraVideocameraKey={selected}{wallKeys}{wallEnabled}{inline}{epoch}{onphase}/>' &&
                videoSlots === 0) videoSlots += 1
            else complain(file, 'CameraVideo must mount once on the camera wall with active demand and a live epoch')
          }
        } else if (lazyDetail && loadsDetail(component.scripts[0], node.name, lazyDetail.condition)) {
          visit(lazyDetail.file)
        } else if (file === SLOT && node.name === 'View') {
          const source = component.source
          const readyBranch = parents.findLast((parent) => parent.type === 'IfBlock' &&
            compact(source.slice(parent.test.start, parent.test.end)) === "$status.status==='ready'")
          const declaration = readyBranch?.consequent.nodes.find((sibling) => sibling.type === 'ConstTag')
          const slot = variable(component.scripts[0], 'slot')
          const status = variable(component.scripts[0], 'status')
          if (declaration && parents.includes(readyBranch.consequent) &&
              compact(source.slice(declaration.start, declaration.end)) === '{@constView=$status.module.default}' &&
              slot && compact(slot.getText()) === 'createModuleSlot(()=>load(),noteFault)' && status?.getText() === 'slot.state') slotViews += 1
          else complain(file, 'untraced dynamic slot view')
        } else {
          complain(file, `untraced component ${node.name}`)
        }
      }
    })
    if (file === CAMERA_VIDEO && videos === 0) complain(file, 'missing <video>')
  }

  visit(ENTRY)
  const mains = scripts.get(MAIN)
  const boot = mains?.statements.find((statement) => ts.isExpressionStatement(statement) &&
    ts.isCallExpression(statement.expression) && statement.expression.expression.getText() === 'mount')
  const app = boot && defaultImports(mains, MAIN).get(boot.expression.arguments[0]?.getText())
  if (app !== APP) complain(MAIN, 'missing connected App mount')
  else visit(app)
  if (entryScripts !== 1 || appSlots !== 1 || homeSlots !== 1 || slotViews !== 1 || lanes.sort().join() !== 'free,keep,wide') {
    complain(HOME, 'incomplete entry, route or three-lane slot coverage')
  }
  for (const template of homeTemplates) {
    if (!visited.has(template)) complain(template, 'missing reachable template coverage')
  }
  if (musicSlots !== 1 || musicTiles !== 1 || musicFrames !== 1) complain(MUSIC_ASSISTANT, 'missing or duplicate music launcher coverage')
  inspectMusicLaunch(components, scripts, complain)
  inspectEpochs(components, complain)
  if (videoSlots !== 1) complain(CAMERA, 'missing camera wall video coverage')
  inspectCameraVideoSource(scripts.get(CAMERA_DRIVER), components.get(CAMERA_VIDEO), complain)
  if (!files.has(CSS)) complain(CSS, 'missing global stylesheet')
  if (!mains?.statements.some((statement) => ts.isImportDeclaration(statement) &&
      statement.moduleSpecifier.text === './styles/app.css')) complain(MAIN, 'missing global stylesheet import')
  if (!files.has(KITCHEN_CSS)) complain(KITCHEN_CSS, 'missing kitchen stylesheet')
  if (!mains?.statements.some((statement) => ts.isImportDeclaration(statement) &&
      statement.moduleSpecifier.text === './styles/kitchen.css')) complain(MAIN, 'missing kitchen stylesheet import')
  return { visited, elements, slots: lanes.length }
}

const boxRules = new Map([
  [CSS, new Map([
    ['.frame', { height: /^100%$/ }],
    ['main', { 'min-height': /^0$/, overflow: /^hidden$/ }],
    ['main > *', { height: /^100%$/ }],
    ['.home', { display: /^grid$/ }],
    ['.place', { display: /^grid$/, 'min-height': /^0$/ }],
    ['.group', { height: /^100%$/, overflow: /^hidden$/ }],
  ])],
  [KITCHEN_CSS, new Map([
    ['.frame', { 'grid-template-rows': frameRows }],
    ['.home', { 'grid-template-columns': homeTracks, 'grid-template-rows': homeTracks }],
    ...['wide', 'keep', 'free'].map((lane) => [`.home > .${lane}`, { display: /^contents$/ }]),
  ])],
])

function inspectStyles(file, root, home, report) {
  const found = new Set()
  const boxes = boxRules.get(file) ?? []
  let declarations = 0
  // Only the bundled Latin face can load on Home. No remote fonts or CSS images.
  const localFont = (rule) => file === KITCHEN_CSS && rule.name === 'font-face' &&
    compact(rule.toString()) === "@font-face{font-family:Roboto;src:url('./Roboto.woff2')format('woff2');font-weight:350800;font-display:swap;}"
  root.walkAtRules((rule) => {
    if (localFont(rule)) return
    if (home && /^(?:import|font-face)$/i.test(rule.name)) report('R11', file, `unsupported @${rule.name}`)
    if (!/^(?:-webkit-)?keyframes$/i.test(rule.name)) return
    rule.walkDecls((declaration) => {
      if (!paintOnly.has(declaration.prop.toLowerCase())) report('R12', file, `keyframes change ${declaration.prop}`)
    })
  })
  root.walkDecls((declaration) => {
    declarations += 1
    const prop = declaration.prop.toLowerCase().replace(/^-webkit-/, '')
    const value = declaration.value.toLowerCase()
    const tokens = value.replace(cssStringsAndComments, '')
    if (home && /\b(?:url|(?:-webkit-)?image-set|image)\s*\(/i.test(tokens)) {
      if (prop === 'src' && localFont(declaration.parent)) return
      // A palette's dress may draw small inline SVG: it never loads on Home, and makes no request.
      if (DRESS_STYLES.has(file) && /^url\("data:image\/svg\+xml,[^"]{1,3000}"\)(?:\s(?:(?!url\(|[\w-]*image|cross-fade|element\()[^"])*)?$/.test(declaration.value)) return
      report('R11', file, `CSS asset in ${declaration.prop}`)
    }
    if (prop === 'backdrop-filter' || /\bblur\s*\(/i.test(tokens)) {
      report('R12', file, `unsupported ${prop === 'backdrop-filter' ? 'backdrop-filter' : 'blur()'}`)
    }
    if (prop === 'transition' || prop === 'transition-property') {
      // The current shorthand names the property first. Require an explicit paint-only property.
      for (const transition of postcss.list.comma(value)) {
        const [target] = postcss.list.space(transition)
        if (target !== 'none' && !paintOnly.has(target)) report('R12', file, `unsupported transition property ${target}`)
      }
    }
    for (const [selector, properties] of boxes) {
      const bounds = properties[prop]
      if (!bounds || !declaration.parent.selectors?.includes(selector)) continue
      found.add(`${selector} ${prop}`)
      if (!bounds.test(value)) report('R11', file, `${selector} ${prop} must keep its fixed box`)
    }
  })
  for (const [selector, declarations] of boxes) {
    for (const prop of Object.keys(declarations)) {
      if (!found.has(`${selector} ${prop}`)) report('R11', file, `missing ${selector} ${prop} box rule`)
    }
  }
  return declarations
}

function inspectTimers(scripts, components, report) {
  const complain = (file, message) => report('R12', file, message)
  const defaults = variable(scripts.get(SESSION), 'DEFAULT_TIMINGS')
  const reportInterval = numeric(variable(scripts.get(TELEMETRY), 'MIN_REPORT_INTERVAL_MS'))
  const seen = new Set()
  const timerFiles = new Set()
  let sites = 0

  function exception(file, key) {
    if (seen.has(key)) complain(file, `additional scheduling call at ${key}`)
    seen.add(key)
  }

  // A trusted pointer press can set one hold timer. Check the exact arm,
  // owning handler and cancellation before exempting it from idle cadence.
  function roomHold(node, owner) {
    const down = owner?.body
    const hold = owner?.parent
    const timer = node.parent
    const delay = variable(scripts.get(ROOM_GESTURES), 'HOLD_MS')
    if (owner?.name?.getText() !== 'down' || hold?.parent?.name?.getText() !== 'tileHold' ||
        !down || timer.parent?.parent !== down || compact(timer.getText()) !== 'timer=setTimeout(start.fire,HOLD_MS)' ||
        numeric(delay) !== 500 || !(delay.parent.parent.flags & ts.NodeFlags.Const)) return false
    const [cancel, , trusted] = down.statements
    const stop = hold.statements.find(step => ts.isFunctionDeclaration(step) && step.name?.text === 'stop')
    return cancel && compact(cancel.getText()) === 'stop()' && trusted &&
      compact(trusted.getText()) === 'if(!event.isTrusted||event.button!==0||!event.isPrimary)return' &&
      compact(stop?.body?.getText() ?? '') === '{clearTimeout(timer)start=undefined}'
  }

  // A sheet that opens takes no press for at most 350 ms: one timer that is never set again.
  // Check its exact call, that end() clears it, and that the one sheet that starts it ends it.
  function openingShield(node, owner) {
    const shield = scripts.get(PRESS_SHIELD)
    const timer = node.parent
    const delay = variable(scripts.get(OPENING), 'OPENING_MS')
    const imported = shield.statements.some(step => compact(step.getText()) === "import{OPENING_MS}from'../core/opening.ts'")
    if (owner?.name?.getText() !== 'coverOpening' || owner.parent !== shield || timer.parent?.parent?.parent !== owner.body ||
        compact(timer.parent.getText()) !== 'consttimer=setTimeout(end,OPENING_MS)' || !imported ||
        !(numeric(delay) > 0 && numeric(delay) <= 350) || !(delay.parent.parent.flags & ts.NodeFlags.Const)) return false
    const end = owner.body.statements.find(step => ts.isFunctionDeclaration(step) && step.name?.text === 'end')
    if (compact(end?.body?.getText() ?? '') !== "{clearTimeout(timer)document.removeEventListener('visibilitychange',hidden)release()}" ||
        compact(owner.body.statements.at(-1).getText()) !== 'returnend') return false
    // Its declaration here, and the import and the one call in the sheet.
    const uses = [...scripts].map(([file, tree]) => [file, tree.text])
      .concat([...components].map(([file, { source }]) => [file, source]))
      .flatMap(([file, text]) => Array(text.match(/\bcoverOpening\b/g)?.length ?? 0).fill(file))
    const sheet = scripts.get(SHEET)?.statements.find(step => ts.isFunctionDeclaration(step) && step.name?.text === 'sheet')
    const answer = sheet?.body.statements.at(-1)?.expression
    const destroy = answer && ts.isObjectLiteralExpression(answer) && answer.properties.find(item => item.name?.getText() === 'destroy')
    return uses.sort().join() === [PRESS_SHIELD, SHEET, SHEET].join() &&
      sheet?.body.statements.some(step => compact(step.getText()) === 'constopened=coverOpening()') &&
      !!destroy && compact(destroy.body?.statements[0]?.getText() ?? '') === 'opened()'
  }

  // A slide glides once per turn or spring back: one transform, at most 280 ms, never repeated.
  function carouselGlide(node, owner) {
    if (owner?.name?.getText() !== 'glide' || compact(node.getText()) !==
        "track?.animate({transform:[from,to].map((part)=>`translateX(${part*100}%)`)},{duration:still?0:280,easing:'cubic-bezier(.2,.7,.3,1)'})") return false
    const still = owner.body.statements.filter(ts.isVariableStatement).flatMap(step => [...step.declarationList.declarations])
      .find(item => item.name.getText() === 'still')
    return compact(still?.initializer?.getText() ?? '') === "globalThis.matchMedia('(prefers-reduced-motion:reduce)').matches"
  }

  // A sheet leaves once, with what dims the page behind it: one position, one opacity, over in
  // 300 ms and never repeated. With reduced motion, or unseen, it closes without a motion.
  function sheetExit(node, owner) {
    const parts = ['node.animate({transform:[`translateY(${from}px)`,`translateY(${height}px)`]},timing)', 'scrim?.animate({opacity:[1-from/height,0]},timing)']
    const part = parts.indexOf(compact(node.getText()))
    const value = (scope, key) => compact(variable(scope, key)?.getText() ?? '')
    const dismiss = scripts.get(SHEET).statements.find(step => ts.isFunctionDeclaration(step) && step.name?.text === 'sheet')
      ?.body.statements.find(step => ts.isFunctionDeclaration(step) && step.name?.text === 'dismiss')
    const steps = dismiss?.body.statements.map(step => compact(step.getText())) ?? []
    const still = steps.indexOf('if(reduced()||document.hidden){options.close();return}')
    const starts = steps.findIndex(step => step.includes('slideOut('))
    const whole = variable(scripts.get(SHEET), 'EXIT_MS')
    if (owner?.name?.getText() !== 'slideOut' || part < 0 || still < 0 || starts < still ||
        !(numeric(whole) > 0 && numeric(whole) <= 300) || !(whole.parent.parent.flags & ts.NodeFlags.Const) ||
        value(owner.body, 'least') !== 'height/EXIT_MS' || value(owner.body, 'fast') !== 'Math.max(speed,least)' ||
        !/^\{duration:Math\.max\(90,\(height-from\)\/fast\),fill:'forwards',easing:`cubic-bezier\([^`]*\)`,?\}$/.test(value(owner.body, 'timing'))) return false
    exception(SHEET, 'sheet exit ' + part)
    return true
  }

  // A sheet that leaves closes even if the browser never says that its motion ended. One timer per
  // exit, due well after the longest motion, and it does nothing once the sheet is gone.
  function sheetGone(node, owner) {
    const [whole, late] = ['EXIT_MS', 'LEFT_MS'].map(key => variable(scripts.get(SHEET), key))
    const end = variable(owner?.body, 'end')
    return owner?.name?.getText() === 'dismiss' && node.parent.parent === owner.body && compact(node.getText()) === 'setTimeout(end,LEFT_MS)' &&
      numeric(late) >= numeric(whole) + 500 && numeric(late) <= 1000 && !!(late.parent.parent.flags & ts.NodeFlags.Const) &&
      compact(end?.getText() ?? '').startsWith('()=>{if(gone)returngone=true')
  }

  // The player has two watchdog arms and one delayed restart. It may open a stream again and
  // again, as cameras stay on screen, but only after it released the last one, with waits that
  // grow to a minute and start over only after a minute of playback.
  function cameraTimer(node, owner) {
    const assignment = node.parent
    const block = assignment.parent?.parent
    if (!ts.isBinaryExpression(assignment) || !block || !ts.isBlock(block)) return false
    const call = compact(assignment.getText())
    const name = owner?.name?.getText()
    const driver = scripts.get(CAMERA_DRIVER)
    const constant = (key) => {
      const value = variable(driver, key)
      return value && (value.parent.parent.flags & ts.NodeFlags.Const) ? compact(value.getText()) : ''
    }
    if (name === 'watchPlayback' && call === 'timer=setTimeout(fail,playbackTimeout)' && constant('playbackTimeout') === '8000') {
      const listener = block.parent.parent
      if (block === owner.body) exception(CAMERA_DRIVER, 'camera startup watchdog')
      else if (ts.isCallExpression(listener) && listener.expression.getText() === 'video.addEventListener' &&
          listener.arguments[0].getText() === "'timeupdate'") exception(CAMERA_DRIVER, 'camera progress watchdog')
      else return false
      return true
    }
    if (name !== 'start' || owner.parent?.parent?.name?.getText() !== 'playCamera' ||
        call !== 'timer=setTimeout(start,RETRY_MS[Math.min(tries++,Array.isArray(target)?3:2)])' ||
        constant('RETRY_MS') !== '[2000,5000,10_000,30_000]' || constant('STEADY_MS') !== '60_000') return false
    const before = block.statements.slice(0, block.statements.indexOf(assignment.parent)).map(step => compact(step.getText()))
    if (before.slice(-2).join() !== 'attempt.abort(),if(performance.now()-since>=STEADY_MS)tries=0') return false
    exception(CAMERA_DRIVER, 'camera retry')
    return true
  }

  function visit(file, node, owner) {
    if (ts.isFunctionDeclaration(node) || ts.isMethodDeclaration(node)) owner = node
    const name = owner?.name?.getText()
    if (ts.isCallExpression(node)) {
      const callee = calleeName(node.expression)
      const [callback, delay] = node.arguments
      const delayText = delay ? compact(delay.getText()) : ''
      if (callee === 'animate' && !ts.isIdentifier(node.expression)) {
        if (file === CAROUSEL && carouselGlide(node, owner)) exception(file, 'carousel glide')
        else if (file !== SHEET || !sheetExit(node, owner)) complain(file, 'unreviewed Web Animation API call')
      }
      if (file === VERSION && node.expression.getText() === 'this.schedule') {
        const knownDelay = new Set(['pollMs', 'Math.min(wait,pollMs)', 'Math.max(remaining,1000)', 'this.options.busyRecheckMs'])
        if (!knownDelay.has(delayText)) complain(file, `unclassified version scheduling delay ${delayText}`)
        else exception(file, `version schedule ${delayText}`)
      }
      if (schedulers.has(callee)) {
        sites += 1
        timerFiles.add(file)
        const knownTimeout = callee === 'setTimeout'
        if (knownTimeout && file === RUNTIME && name === 'tick' && callback?.getText() === 'tick') {
          exception(file, 'aligned display clock')
          const step = variable(owner.body, 'step')
          const idle = step && ts.isConditionalExpression(step) && step.whenFalse
          const movieMs = numeric(variable(scripts.get('src/core/movie-view.ts'), 'GLANCE_MS'))
          if (delayText !== 'step-(time%step)+20' || !idle || !ts.isConditionalExpression(idle) ||
              step.condition.getText() !== 'everySecond' || numeric(step.whenTrue) !== 1000 ||
              idle.condition.getText() !== 'rotating' || idle.whenTrue.getText() !== 'GLANCE_MS' ||
              movieMs !== 15_000 || numeric(idle.whenFalse) !== 60_000) {
            complain(file, 'clock must align to the minute, movie shelf or active countdown boundary')
          }
        } else if (knownTimeout && file === SESSION && name === '#scheduleRetry' && delayText === 'delay' &&
            callback && compact(callback.getText()) === '()=>{this.#retryTimer=nullthis.#connectNow()}') {
          exception(file, 'reconnect backoff')
        } else if (knownTimeout && file === VERSION && name === 'schedule' && delayText === 'delay' &&
            callback && compact(callback.getText()) === '()=>{this.timer=nullrun()}') {
          exception(file, 'version scheduling adapter')
        } else if (knownTimeout && file === ROOM_GESTURES && roomHold(node, owner)) {
          exception(file, 'room tile hold')
        } else if (knownTimeout && file === PRESS_SHIELD && openingShield(node, owner)) {
          exception(file, 'opening shield')
        } else if (knownTimeout && file === FIRST_READ && name === 'later' && delayText === '1000+ms+Math.random()*1000') {
          exception(file, 'first read again')
        } else if (knownTimeout && file === SHEET && sheetGone(node, owner)) {
          exception(file, 'sheet deadline')
        } else if (!(knownTimeout && file === CAMERA_DRIVER && cameraTimer(node, owner))) {
          let ms = numeric(delay)
          if (knownTimeout && file === RUNTIME && delayText === 'MIN_REPORT_INTERVAL_MS') ms = reportInterval
          if (knownTimeout && file === SESSION && delayText === 'GRACE_MS') ms = numeric(variable(scripts.get(SESSION), 'GRACE_MS'))
          if (knownTimeout && file === SESSION && delayText.startsWith('this.timings.')) {
            ms = numeric(property(defaults, delayText.slice('this.timings.'.length)))
          }
          if (knownTimeout && file === COMMANDS && delayText.startsWith('this.#host.timings.')) {
            ms = numeric(property(defaults, delayText.slice('this.#host.timings.'.length)))
          }
          if ((callee !== 'setTimeout' && callee !== 'setInterval') || !(ms >= 1000)) {
            complain(file, `${callee} has sub-second or unclassified delay (${delayText || 'none'})`)
          }
        }
      }
    }
    if (file === VERSION && ts.isBinaryExpression(node) && node.left.getText() === 'this.options' &&
        ts.isObjectLiteralExpression(node.right)) {
      for (const name of ['pollMs', 'busyRecheckMs', 'retryBaseMs', 'retryCapMs', 'idleMs']) {
        if (!(numeric(property(node.right, name)) >= 1000)) complain(file, `${name} must be at least 1000 ms`)
      }
    }
    ts.forEachChild(node, (child) => visit(file, child, owner))
  }

  let inspected = 0
  for (const [file, tree] of scripts) {
    inspected += 1
    visit(file, tree)
  }
  for (const [file, component] of components) {
    inspected += component.scripts.length
    for (const tree of component.scripts) visit(file, tree)
    // Script blocks and template expressions have separate ASTs in Svelte.
    walkMarkup(component.ast.fragment, (node, parents) => {
      if (['CallExpression', 'OptionalCallExpression'].includes(node.type) &&
          !parents.some((parent) => ['CallExpression', 'OptionalCallExpression'].includes(parent.type))) {
        visit(file, script(`(${component.source.slice(node.start, node.end)})`, file + '.ts'))
      }
    })
  }
  for (const key of ['aligned display clock', 'reconnect backoff', 'version scheduling adapter',
    'camera startup watchdog', 'camera progress watchdog', 'camera retry', 'room tile hold', 'opening shield',
    'carousel glide', 'sheet exit 0', 'sheet exit 1', 'sheet deadline']) {
    if (!seen.has(key)) complain('client', `missing coverage of ${key}`)
  }
  if (sites === 0) complain('client', 'no timer sites inspected')
  return { inspected, sites, timerFiles: timerFiles.size }
}

export function inspectPanel(files) {
  const violations = []
  const report = (rule, file, message) => violations.push(`${rule} ${file} ${message}`)
  const components = readComponents(files)
  const scripts = new Map([...files].filter(([file]) => /\.[cm]?[jt]sx?$/.test(file))
    .map(([file, source]) => [file, script(source, file)]))
  const home = inspectHome(files, components, scripts, report)
  // Controls that stay on a held Home follow one flag. Only the grants of Home's own answer set it.
  const acts = [...files].flatMap(([file, source]) => [...source.matchAll(/\bhomeActs\.(?:set|update)\(.*/g)].map(([call]) => `${file} ${call}`))
  if (files.has(RUNTIME) && acts.join() !== RUNTIME + ' homeActs.set(!!grants(state)?.length)') report('R11', RUNTIME, 'homeActs must follow the grants alone')

  const styles = [...files].filter(([file]) => file.endsWith('.css'))
  for (const [file, { ast, source }] of components) {
    if (ast.css) styles.push([file, ast.css.content.styles])
    walkMarkup(ast.fragment, (node) => {
      if (motionDirectives.has(node.type)) report('R12', file, `unreviewed Svelte ${node.type}`)
      if (node.type === 'Attribute' && node.name === 'style' && node.value !== true) {
        const value = Array.isArray(node.value) ? node.value : [node.value]
        if (value.some((part) => part.type !== 'Text')) report('R12', file, 'unreviewed dynamic inline style')
        else styles.push([file, `x { ${value.map((part) => part.data).join('')} }`])
      }
      // Svelte takes braces in an attribute for code: "[0-9]{2}" asks for a digit and a 2, and nothing says so.
      if (node.type === 'Attribute' && node.name.toLowerCase() === 'pattern' && Array.isArray(node.value) &&
          node.value.some(part => part.type !== 'Text')) report('R11', file, 'braces inside a pattern are code')
      if (node.type === 'StyleDirective' && /^(?:-webkit-)?(?:filter|backdrop-filter|transition|animation)(?:-|$)/i.test(node.name)) {
        report('R12', file, `unreviewed Svelte style:${node.name}`)
      }
      if (file === ENTRY && node.type === 'RegularElement' && node.name === 'style') {
        styles.push([file, source.slice(node.fragment.nodes[0]?.start, node.fragment.nodes.at(-1)?.end)])
      }
    })
  }
  const styleDeclarations = styles.reduce((count, [file, value]) =>
    count + inspectStyles(file, postcss.parse(value, { from: file }), file.endsWith('.css') || home.visited.has(file), report), 0)
  if (styleDeclarations === 0) report('R12', 'client', 'no CSS declarations inspected')
  const timers = inspectTimers(scripts, components, report)

  return {
    violations,
    coverage: {
      homeViewsInspected: Number(home.visited.has(HOME)),
      homeTemplatesInspected: home.visited.size,
      homeElementsInspected: home.elements,
      homeSlotSitesInspected: home.slots,
      styleFilesInspected: new Set(styles.map(([file]) => file)).size,
      styleDeclarationsInspected: styleDeclarations,
      scriptBlocksAndFilesInspected: timers.inspected,
      timerFilesInspected: timers.timerFiles,
      timerSitesInspected: timers.sites,
    },
  }
}
