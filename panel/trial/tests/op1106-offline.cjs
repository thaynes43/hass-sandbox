#!/usr/bin/env node
'use strict';
// OP1106 offline check for panel/trial/index.html.
//
//   NODE_PATH=<dir holding playwright> nice -n 19 node panel/trial/tests/op1106-offline.cjs
//
// One muted headless Chromium, one page at a time, every gesture a touch tap sent in series.
// The page is served from memory under a strict hash-only CSP. Every other request is refused
// and counted. Nothing here reaches a device, Home Assistant or the network.
//
// OP1106_TARGET     another HTML file to check (used for the failing run against b2dea61)
// OP1106_REFERENCE  the b2dea61 fixture, to compare frame geometry with (optional)
// OP1106_OUT        screenshot directory (default: a new directory under the OS temp dir)
const fs = require('fs'), os = require('os'), path = require('path'), crypto = require('crypto');
const { chromium } = require('playwright');

const FILE = path.resolve(process.env.OP1106_TARGET || path.join(__dirname, '..', 'index.html'));
const SUMS = path.join(__dirname, '..', 'index.html.sha256');
const REFERENCE = process.env.OP1106_REFERENCE ? path.resolve(process.env.OP1106_REFERENCE) : '';
const OUT = process.env.OP1106_OUT || fs.mkdtempSync(path.join(os.tmpdir(), 'op1106-'));
const ORIGIN = 'http://op1106-trial.invalid', PAGE = ORIGIN + '/index.html', REF = ORIGIN + '/reference.html';
const KEY = 'op1106.panel-trial.layout.v1.second-display.everyday';
const html = fs.readFileSync(FILE, 'utf8');
const digest = crypto.createHash('sha256').update(fs.readFileSync(FILE)).digest('hex');
const hash = text => "'sha256-" + crypto.createHash('sha256').update(text, 'utf8').digest('base64') + "'";
const block = tag => (html.match(new RegExp('<' + tag + '>([\\s\\S]*?)</' + tag + '>')) || [, ''])[1];
const CSP = `default-src 'none'; script-src ${hash(block('script'))}; style-src ${hash(block('style'))}; ` +
  `img-src data:; base-uri 'none'; form-action 'none'`;

const results = [];
const check = (name, ok, detail = '') => {
  results.push({ name, ok: !!ok, detail });
  console.log((ok ? 'PASS  ' : 'FAIL  ') + name + (ok || !detail ? '' : '\n        ' + String(detail).slice(0, 600)));
};
const section = async (name, run) => {
  try { await run(); } catch (error) { check(name + ' (aborted)', false, error.message.split('\n')[0]); }
};
const eq = (a, b) => JSON.stringify(a) === JSON.stringify(b);

// Counts every sound, network or navigation attempt the page makes. Installed before page script.
const probe = () => {
  const p = window.__probe = { audio: 0, net: 0, csp: [] };
  const sound = function () { p.audio++; return new Proxy(function () {}, { get: () => () => ({}) }); };
  for (const name of ['AudioContext', 'webkitAudioContext', 'OfflineAudioContext', 'Audio']) {
    try { Object.defineProperty(window, name, { configurable: true, writable: true, value: sound }); } catch { /* absent */ }
  }
  try { HTMLMediaElement.prototype.play = function () { p.audio++; return Promise.resolve(); }; } catch { /* absent */ }
  try { window.speechSynthesis.speak = () => { p.audio++; }; } catch { /* absent */ }
  try { navigator.vibrate = () => { p.audio++; return false; }; } catch { /* absent */ }
  const net = () => { p.net++; throw new Error('OP1106 probe refused a network call'); };
  for (const name of ['fetch', 'XMLHttpRequest', 'WebSocket', 'EventSource', 'open', 'Worker', 'SharedWorker']) {
    try { Object.defineProperty(window, name, { configurable: true, writable: true, value: net }); } catch { /* absent */ }
  }
  try { navigator.sendBeacon = net; } catch { /* absent */ }
  document.addEventListener('securitypolicyviolation', e => p.csp.push(e.violatedDirective + ' ' + e.blockedURI));
};

// Runs in the page. Reports the demo mark, the frame and every control that is cut off.
const audit = () => {
  const problems = [];
  const name = el => (el.getAttribute('aria-label') || el.dataset.action || el.dataset.arrange || el.textContent || el.tagName).trim().slice(0, 40);
  const mark = document.querySelector('#demo-mark');
  if (!mark) problems.push('no #demo-mark');
  else {
    const r = mark.getBoundingClientRect(), s = getComputedStyle(mark);
    if (!/demo/i.test(mark.textContent)) problems.push('demo mark has no DEMO text');
    if (s.display === 'none' || s.visibility !== 'visible' || Number(s.opacity) < 1) problems.push('demo mark hidden');
    if (r.width < 1900 || r.height < 24 || r.top < 0 || r.bottom > innerHeight + 0.5) problems.push('demo mark box ' + JSON.stringify(r));
    for (const x of [r.left + 60, r.left + r.width / 2, r.right - 60]) {
      const top = document.elementFromPoint(x, r.top + r.height / 2);
      if (!top || !top.closest('#demo-mark')) problems.push('demo mark covered at x=' + Math.round(x));
    }
    if (mark.closest('main')) problems.push('demo mark is inside the redrawn frame');
  }
  const doc = document.documentElement;
  if (doc.scrollWidth > innerWidth || doc.scrollHeight > innerHeight) problems.push('page scrolls');
  const scrolls = el => /(auto|scroll)/.test(getComputedStyle(el).overflowY + getComputedStyle(el).overflowX);
  for (const el of document.querySelectorAll('main button, main input, main [role=switch], main [data-arr], main header > *, main .rail')) {
    const r = el.getBoundingClientRect();
    if (!r.width || !r.height) { problems.push('zero size: ' + name(el)); continue; }
    let scrolled = false;
    for (let p = el.parentElement; p && p !== document.body; p = p.parentElement) {
      const s = getComputedStyle(p);
      if (scrolls(p) && (p.scrollHeight > p.clientHeight + 1 || p.scrollWidth > p.clientWidth + 1)) { scrolled = true; break; }
      if (s.overflowX !== 'visible' || s.overflowY !== 'visible') {
        const b = p.getBoundingClientRect();
        if (r.left < b.left - 1 || r.top < b.top - 1 || r.right > b.right + 1 || r.bottom > b.bottom + 1) {
          problems.push('clipped by ' + (p.id || p.className) + ': ' + name(el));
        }
      }
    }
    if (scrolled) continue;
    if (r.left < 31.5 || r.top < 23.5 || r.right > 1888.5 || r.bottom > 1056.5) problems.push('outside frame: ' + name(el) + ' ' + [r.left, r.top, r.right, r.bottom].map(Math.round));
    if ((el.tagName === 'BUTTON' || el.tagName === 'HEADER') && !scrolls(el) &&
        (el.scrollWidth > el.clientWidth + 1 || el.scrollHeight > el.clientHeight + 1)) problems.push('content cut off: ' + name(el));
    if (el.closest('header') && el.tagName === 'BUTTON' && (r.width < 64 || r.height < 64)) problems.push('small target: ' + name(el));
  }
  const header = document.querySelector('main header');
  if (header) {
    const kids = [...header.children].map(k => k.getBoundingClientRect());
    for (let i = 1; i < kids.length; i++) if (kids[i].left < kids[i - 1].right - 0.5) problems.push('header parts overlap');
  }
  return problems;
};
const rects = () => {
  const box = el => { const r = el.getBoundingClientRect(); return [r.left, r.top, r.width, r.height].map(v => Math.round(v * 100) / 100); };
  const out = {};
  for (const el of document.querySelectorAll('[data-card]')) out[el.dataset.card] = box(el);
  out.rail = box(document.querySelector('.rail'));
  out.rooms = [...document.querySelectorAll('.rail button')].map(el => [el.dataset.room, ...box(el)]);
  return out;
};
const classRects = () => {
  const out = {};
  for (const sel of ['header', '.notice', '.agenda', '.player', '.poster', '#slot', '#lunch', '.schedule', '.climate', '.entries',
    '.utilities', '.board', '.rail', '.rail button', '.room', '.room > .line', '.bank', '.unit', '.timer', '.event', '.day']) {
    out[sel] = [...document.querySelectorAll(sel)].map(el => { const r = el.getBoundingClientRect(); return [r.left, r.top, r.width, r.height].map(Math.round).join(','); });
  }
  return out;
};

// Stands in for an ICU build whose numeric dates come out in another order, with other punctuation
// or without padding. Only date-only formatters change. Time formatters are left alone.
const icu = cfg => {
  const proto = Intl.DateTimeFormat.prototype;
  const realParts = proto.formatToParts, realFormat = Object.getOwnPropertyDescriptor(proto, 'format').get;
  const dateOnly = f => { const o = f.resolvedOptions(); return !!o.day && !o.hour; };
  const parts = (f, date) => {
    const real = Object.fromEntries(realParts.call(f, date).filter(p => p.type !== 'literal').map(p => [p.type, p.value]));
    const out = [];
    cfg.order.forEach((type, i) => {
      if (i) out.push({ type: 'literal', value: cfg.gap });
      out.push({ type, value: cfg.pad ? real[type] : String(Number(real[type])) });
    });
    return out;
  };
  proto.formatToParts = function (date) { return dateOnly(this) ? parts(this, date) : realParts.call(this, date); };
  Object.defineProperty(proto, 'format', { configurable: true, get() {
    const f = this, real = realFormat.call(f);
    return date => dateOnly(f) ? parts(f, date).map(p => p.value).join('') : real(date);
  } });
};

(async () => {
  console.log(`target  ${FILE}\nsha256  ${digest}\nout     ${OUT}\n`);
  const browser = await chromium.launch({ headless: true, args: ['--mute-audio', '--disable-background-networking', '--no-first-run'] });
  console.log('browser Chromium ' + browser.version() + ' (headless, muted)');
  const requests = [], refused = [], errors = [];
  const shots = [];

  async function open(extraInit, viewport = { width: 1920, height: 1080 }, timezoneId = 'UTC') {
    // Second-display profile: 1920 x 1080 CSS px at 1x, touch only.
    const context = await browser.newContext({ viewport, deviceScaleFactor: 1, hasTouch: true, timezoneId, locale: 'en-US', serviceWorkers: 'block' });
    await context.route('**/*', route => {
      const url = route.request().url();
      requests.push(url);
      if (url === PAGE) return route.fulfill({ status: 200, headers: { 'content-type': 'text/html; charset=utf-8', 'content-security-policy': CSP, 'cache-control': 'no-store' }, body: html });
      if (url === REF && REFERENCE) return route.fulfill({ status: 200, headers: { 'content-type': 'text/html; charset=utf-8' }, body: fs.readFileSync(REFERENCE, 'utf8') });
      refused.push(url);
      return route.abort('blockedbyclient');
    });
    await context.addInitScript(probe);
    if (extraInit) await context.addInitScript(extraInit);
    const page = await context.newPage();
    page.setDefaultTimeout(8000);
    page.on('pageerror', e => errors.push('pageerror: ' + e.message));
    page.on('console', msg => { if (msg.type() === 'error') errors.push('console: ' + msg.text()); });
    return { context, page };
  }
  const settle = page => page.evaluate(() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done))));
  // A touch tap at the centre of the element, after confirming nothing covers that point.
  async function tap(page, selector) {
    const target = page.locator(selector).first();
    const box = await target.boundingBox();
    if (!box) throw new Error('nothing to tap: ' + selector);
    const x = box.x + box.width / 2, y = box.y + box.height / 2;
    const hit = await target.evaluate((el, at) => { const top = document.elementFromPoint(at.x, at.y); return !!top && (el.contains(top) || top.contains(el)); }, { x, y });
    if (!hit) throw new Error('covered: ' + selector);
    await page.touchscreen.tap(x, y);
    await settle(page);
  }
  const shot = async (page, name) => { const file = path.join(OUT, name + '.png'); await page.screenshot({ path: file }); shots.push(file); };
  const view = page => page.evaluate(() => document.documentElement.dataset.view);
  const order = page => page.evaluate(() => ({
    cards: [...document.querySelectorAll('[data-card]')].map(el => el.dataset.card),
    rooms: [...document.querySelectorAll('.rail button')].map(el => el.dataset.room)
  }));
  const viewAudit = async (page, name) => { const found = await page.evaluate(audit); check('view ' + name + ': demo mark shown, nothing cut off', !found.length, found.join(' | ')); };
  const stored = page => page.evaluate(key => localStorage.getItem(key), KEY);
  const state = page => page.evaluate(() => ({ ...document.documentElement.dataset }));

  // ---------------------------------------------------------------- source
  await section('source', async () => {
    check('digest matches panel/trial/index.html.sha256', process.env.OP1106_TARGET || (fs.existsSync(SUMS) && fs.readFileSync(SUMS, 'utf8').split(/\s+/)[0] === digest), 'expected ' + digest);
    const banned = [/AudioContext/, /new\s+Audio\b/, /<audio|<video|<iframe|<embed|<object|<img|<link\s+rel="stylesheet"/i, /\.play\(\)/, /speechSynthesis/, /vibrate/,
      /\bfetch\(/, /XMLHttpRequest/, /WebSocket/, /EventSource/, /sendBeacon/, /serviceWorker/, /\bimport\(|\bimport\s/, /\bsrc=/, /url\(/, /@import/,
      /https?:\/\//, /\son[a-z]+="/, /\sstyle="/, /setAttribute\('style'/, /\beval\(|new Function/, /document\.cookie|indexedDB|sessionStorage/];
    const hits = banned.filter(rule => rule.test(html)).map(String);
    check('source has no sound, network, import, inline handler or inline style', !hits.length, hits.join(' '));
    check('one inline script and one inline style block', (html.match(/<script/g) || []).length === 1 && (html.match(/<style/g) || []).length === 1);
    check('favicon is an inline empty icon', /<link rel="icon" href="data:,">/.test(html));
    check('title is unique and stable', /<title>OP1106 Panel MVP trial · DEMO fixture · Everyday<\/title>/.test(html));
    check('artifact is small', html.length < 100000, html.length + ' bytes');
  });

  // ---------------------------------------------------------------- main touch run
  const { context, page } = await open();
  await section('load', async () => {
    await page.goto(PAGE);
    await settle(page);
    check('page loads under a hash-only CSP with no violation', eq(await page.evaluate(() => window.__probe.csp), []), JSON.stringify(await page.evaluate(() => window.__probe.csp)));
    check('starts on Home with the preset', eq(await state(page), { view: 'sample', layoutSource: 'preset', layoutSaved: 'true' }), JSON.stringify(await state(page)));
    check('profile label reads Second display · Demo', /Second display · Demo/.test(await page.locator('[data-action=review]').innerText()));
  });

  await section('slots', async () => {
    const got = await page.evaluate(rects);
    const want = { notifications: [32, 136, 920, 320], calendar: [32, 472, 452, 448], sonos: [500, 472, 452, 232], movies: [500, 720, 218, 200],
      photos: [734, 720, 218, 200], timers: [968, 136, 452, 280], 'school-lunch': [968, 432, 452, 315], 'school-schedule': [968, 763, 452, 157],
      climate: [1436, 136, 452, 200], access: [1436, 352, 452, 156], status: [1436, 524, 452, 192], vestaboard: [1436, 732, 452, 188] };
    for (const [id, box] of Object.entries(want)) check('slot ' + id + ' at ' + box.join(','), eq(got[id], box), JSON.stringify(got[id]));
    check('room rail at 32,936,1856,120 with twelve 140 px targets', eq(got.rail, [32, 936, 1856, 120]) && got.rooms.length === 12 &&
      got.rooms.every((r, i) => r[1] === 32 + i * 156 && r[3] === 140 && r[4] === 120), JSON.stringify(got.rail));
    check('rooms in deployed order', eq(got.rooms.map(r => r[0]), ['shed', 'front-yard', 'back-yard', 'driveway-garage', 'entrance', 'kitchen-dining',
      'living-room', 'study-foyer', 'primary', 'cloffice', 'kids-bedrooms', 'bed-bath-beyond']));
  });

  const names = ['Shed', 'Front Yard', 'Back Yard', 'Driveway & Garage', 'Entrance', 'Kitchen & Dining', 'Living Room', 'Study & Foyer', 'Primary', 'Cloffice', 'Kids Bedrooms', 'Bed, Bath, & Beyond'];
  const details = ['Calendar', 'Music Assistant', 'Movies', 'Photos', 'School lunch', 'School schedule', 'Climate', 'Garage', 'Locks', 'CCTV', 'Health checks', 'Vestaboard'];
  for (const theme of ['day', 'night']) {
    await section('views ' + theme, async () => {
      if (theme === 'night') { await tap(page, '[data-action=theme]'); check('night theme applies', await page.evaluate(() => document.body.classList.contains('night'))); }
      const canvas = await page.evaluate(() => getComputedStyle(document.body).backgroundColor);
      check(theme + ' canvas colour matches the reference palette', canvas === (theme === 'day' ? 'rgb(239, 241, 235)' : 'rgb(16, 24, 23)'), canvas);
      await viewAudit(page, theme + ' home');
      await shot(page, theme + '-home');
      for (let i = 0; i < 12; i++) {
        await tap(page, `.rail button:nth-child(${i + 1})`);
        const got = await page.evaluate(() => ({ title: document.querySelector('.room h1')?.textContent, current: document.querySelector('.rail [aria-current]')?.getAttribute('aria-label'),
          label: [...document.querySelectorAll('.rail button')].map(b => b.textContent.trim()), wide: document.querySelector('#wide').getBoundingClientRect().width }));
        check(`${theme} room ${i + 1} opens ${names[i]} with its rail label current`, got.title === names[i] && got.current === names[i] && got.label[i] === names[i] && got.wide === 920, JSON.stringify(got).slice(0, 200));
        await viewAudit(page, theme + ' ' + names[i]);
        if ([1, 5, 8].includes(i)) await shot(page, `${theme}-room-${i}`);
      }
      await tap(page, '[data-action=home]');
      check(theme + ' Back returns Home', (await view(page)) === 'sample' && await page.locator('.notice').count() === 1);
      for (const name of details) {
        await tap(page, `[data-action="open:${name}"]`);
        const title = await page.evaluate(() => document.querySelector('#wide h1')?.textContent);
        check(`${theme} detail ${name} opens`, title === name && (await view(page)) === 'sample:' + name, title);
        await viewAudit(page, theme + ' detail ' + name);
        if (['Calendar', 'Climate', 'Garage', 'Locks'].includes(name)) await shot(page, `${theme}-detail-${name.toLowerCase()}`);
        await tap(page, '[data-action=home]');
      }
      check(theme + ' Home after details', (await view(page)) === 'sample');
      await tap(page, '[data-action=review]');
      await viewAudit(page, theme + ' demo options');
      await shot(page, theme + '-demo-options');
      for (let i = 0; i < 6; i++) { await tap(page, `[data-action="state:${i}"]`); await viewAudit(page, theme + ' component sheet ' + i); }
      await tap(page, '[data-action=sample]');
    });
  }
  await section('back to day', async () => { await tap(page, '[data-action=theme]'); check('day theme restored', !(await page.evaluate(() => document.body.classList.contains('night')))); });

  // ---------------------------------------------------------------- interactions
  await section('interactions', async () => {
    const index = () => page.evaluate(() => document.querySelector('.notice .index').textContent.replace(/\s+/g, ' ').trim());
    await tap(page, '[data-action=next]');
    check('notification next shows 2 / 3', /2 \/ 3/.test(await index()), await index());
    await tap(page, '[data-action=dismiss]');
    check('notification dismiss leaves 2', /\/ 2/.test(await index()), await index());
    const swipe = await open();
    await swipe.page.goto(PAGE); await settle(swipe.page);
    const client = await swipe.context.newCDPSession(swipe.page);
    for (const [type, x] of [['touchStart', 700], ['touchMove', 600], ['touchMove', 480], ['touchEnd', 480]]) {
      await client.send('Input.dispatchTouchEvent', { type, touchPoints: type === 'touchEnd' ? [] : [{ x, y: 220, id: 1 }] });
    }
    await settle(swipe.page);
    const swiped = await swipe.page.evaluate(() => document.querySelector('.notice .index').textContent.replace(/\s+/g, ' ').trim());
    check('a left swipe on the notice steps to 2 / 3', /2 \/ 3/.test(swiped), swiped);
    await swipe.context.close();
    await tap(page, '[data-action=play]');
    check('Sonos transport toggles locally', await page.locator('[data-action=play]').getAttribute('aria-label') === 'Play music');
    await tap(page, '.rail [data-room=shed]');
    await tap(page, '[data-action="ask:Fan"]');
    check('a room switch only shows Pending', /Pending/.test(await page.locator('[data-action="ask:Fan"]').innerText()) && await page.locator('[data-action="ask:Fan"]').isDisabled());
    await tap(page, '[data-action=reply]');
    await tap(page, '.rail [data-room=front-yard]');
    const lit = () => page.evaluate(() => document.querySelectorAll('.yard [aria-pressed=true]').length);
    const was = await lit();
    await tap(page, '[data-action="lamp:1"]');
    check('Front Yard has 19 lights and a tap toggles one', await page.locator('.yard button').count() === 19 && (await lit()) === was + 1);
    await tap(page, '[data-action=home]');
    await tap(page, '[data-action="open:Climate"]');
    await tap(page, '[data-action="up:0"]');
    check('Climate target steps to 72', /Set to 72°/.test(await page.locator('#wide').innerText()));
    await tap(page, '[data-action=home]');
    await tap(page, '[data-action="open:Locks"]');
    await tap(page, '[data-action="lock:0:Lock"]');
    check('Lock request shows pending', /Locking…/.test(await page.locator('#wide').innerText()));
    await tap(page, '[data-action=timeout]');
    check('Lock request fails at the 60 s sample', /Lock failed after 60 s/.test(await page.locator('#wide').innerText()));
    await tap(page, '[data-action=clear]');
    await tap(page, '[data-action=home]');
  });

  // ---------------------------------------------------------------- timers
  await section('timers', async () => {
    const slot = () => page.evaluate(() => { const box = el => { const r = el.getBoundingClientRect(); return [r.left, r.top, r.width, r.height].map(v => Math.round(v * 10) / 10); };
      return { slot: box(document.querySelector('#slot')), rows: [...document.querySelectorAll('#slot .timer')].map(el => [Number(el.dataset.slot), ...box(el)]), countdown: !!document.querySelector('#slot .countdown') }; });
    const expect = [[0, []], [1, [0]], [2, [0, 1]], [3, [0, 1, 2]], [1, [1]], [1, [2]]];
    for (let i = 0; i < 6; i++) {
      await tap(page, '[data-action=review]');
      await tap(page, `[data-action="count:${i}"]`);
      const got = await slot();
      const height = expect[i][0] ? (280 - 16 - 8 * (expect[i][0] - 1)) / expect[i][0] : 0;
      const placed = got.rows.every((r, n) => Math.abs(r[1] - 976) < 0.6 && Math.abs(r[2] - (144 + n * (height + 8))) < 0.6 && Math.abs(r[3] - 436) < 0.6 && Math.abs(r[4] - height) < 0.6);
      check(`timer snapshot ${i}: slot fixed at 968,136,452,280 with rows ${JSON.stringify(expect[i][1])}`, eq(got.slot, [968, 136, 452, 280]) && eq(got.rows.map(r => r[0]), expect[i][1]) && placed && got.countdown === !expect[i][0], JSON.stringify(got));
      await viewAudit(page, 'timer snapshot ' + i);
      if (i === 3) await shot(page, 'day-timers-3-ringing');
    }
    await tap(page, '[data-action=review]');
    await tap(page, '[data-action=ring]');
    check('ringing snapshot shows the amber row', await page.locator('#slot .timer.warn').count() === 1 && /Rice done/.test(await page.locator('#slot .timer.warn').innerText()));
    check('no sound prompt is offered', await page.locator('[data-action=sound]').count() === 0);
    await tap(page, '[data-action="add:0"]');
    check('+1 min changes the Oven sample only', /13:08/.test(await page.locator('#slot [data-slot="0"]').innerText()));
    await tap(page, '[data-action="stop:2"]');
    check('Stop removes only the ringing slot', eq((await slot()).rows.map(r => r[0]), [0, 1]));
    await tap(page, '[data-action="cancel:1"]');
    check('Cancel asks first', /Cancel\?/.test(await page.locator('#slot [data-slot="1"]').innerText()));
    await tap(page, '[data-action="cancel:1"]');
    check('second Cancel removes that slot', eq((await slot()).rows.map(r => r[0]), [0]) && eq((await slot()).slot, [968, 136, 452, 280]));
  });

  // ---------------------------------------------------------------- calendar A/B/C
  await section('calendar', async () => {
    const want = [[3, 4, ['2026-12-07', '2026-12-08']], [4, 5, ['2026-12-07', '2026-12-08']], [3, 3, ['2026-12-07', '2026-12-09']], [7, 8, ['2026-12-07', '2026-12-08']]];
    for (let i = 0; i < 4; i++) {
      await tap(page, '[data-action=review]');
      await tap(page, `[data-action="cal:${i}"]`);
      const homeRows = await page.evaluate(() => ({ events: document.querySelectorAll('.agenda .event').length, days: [...document.querySelectorAll('.agenda .day')].map(d => d.dataset.day),
        text: document.querySelector('.agenda').innerText, more: /Scroll for more/.test(document.querySelector('.agenda').innerText) }));
      await tap(page, '[data-action="open:Calendar"]');
      const all = await page.locator('.diary .event').count();
      check(`calendar ${'ABC'[i] || 'busy'}: Home shows ${want[i][0]} through its last day, detail ${want[i][1]}`, homeRows.events === want[i][0] && all === want[i][1] && eq(homeRows.days, want[i][2]) && homeRows.more === (i === 3), JSON.stringify(homeRows).slice(0, 300));
      if (i === 1) check('calendar B keeps 8:30 pm New York on Tuesday', /Choir rehearsal\s*8:30 pm/.test(homeRows.text));
      if (i === 2) { check('calendar C keeps the date-only entry on Wednesday · Dec 9', /Wednesday · Dec 9[\s\S]*Recycling\s*All day/.test(homeRows.text), homeRows.text); await shot(page, 'day-calendar-c'); }
      await tap(page, '[data-action=home]');
      await viewAudit(page, 'calendar fixture ' + i);
    }
    await tap(page, '[data-action=review]');
    await tap(page, '[data-action=reset]');
    await viewAudit(page, 'after Reset fixtures');
    check('Reset fixtures returns the default sample', (await view(page)) === 'sample' && await page.locator('#slot .timer').count() === 2);
  });

  // ---------------------------------------------------------------- arrange
  let arranged;
  await section('arrange', async () => {
    const base = await page.evaluate(rects), baseOrder = await order(page);
    await tap(page, '.rail [data-room=primary]');
    await tap(page, '[data-action=arrange]');
    check('Arrange opens on Home from a room', (await view(page)) === 'arrange' && await page.locator('.notice').count() === 1);
    const controls = async () => page.evaluate(() => Object.fromEntries([...document.querySelectorAll('[data-arrange]')].map(b => [b.dataset.arrange, !b.disabled])));
    check('Undo and Restore preset start disabled, Cancel and Done enabled', eq(await controls(), { undo: false, restore: false, cancel: true, done: true }), JSON.stringify(await controls()));
    await viewAudit(page, 'arrange idle');
    await shot(page, 'day-arrange-idle');
    const marks = () => page.evaluate(() => Object.fromEntries([...document.querySelectorAll('[data-arr]')].map(el => [el.dataset.card || el.dataset.room, el.dataset.arr + '/' + el.getAttribute('aria-disabled')])));
    let got = await marks();
    check('timers, school and notifications are fixed and marked disabled', ['notifications', 'timers', 'school-lunch', 'school-schedule'].every(id => got[id] === 'fixed/true'), JSON.stringify(got));
    check('fixed cards show a visible Fixed label', (await page.evaluate(() => getComputedStyle(document.querySelector('[data-card=timers]'), '::after').content)) === '"Fixed"');
    await tap(page, '[data-card=timers]');
    await tap(page, '[data-card=school-lunch]');
    check('tapping fixed cards changes nothing', eq(await order(page), baseOrder) && !(await controls()).undo);
    await tap(page, '[data-card=movies]');
    got = await marks();
    check('selecting Movies leaves only Photos as a target', got.movies === 'picked/false' && got.photos === 'match/false' &&
      Object.entries(got).every(([id, mark]) => ['movies', 'photos'].includes(id) || /\/true$/.test(mark)), JSON.stringify(got));
    await viewAudit(page, 'arrange with a selection');
    await shot(page, 'day-arrange-selected');
    await tap(page, '[data-card=climate]');
    await tap(page, '.rail [data-room=shed]');
    check('a disabled target does not swap', eq(await order(page), baseOrder));
    await tap(page, '[data-card=photos]');
    let now = await page.evaluate(rects);
    check('Movies and Photos trade slots exactly', eq(now.movies, base.photos) && eq(now.photos, base.movies) && (await controls()).undo);
    await tap(page, '.rail [data-room=shed]');
    await tap(page, '.rail [data-room=primary]');
    now = await page.evaluate(rects);
    check('Shed and Primary trade rail positions, rail geometry unchanged', now.rooms[0][0] === 'primary' && now.rooms[8][0] === 'shed' && eq(now.rail, base.rail) &&
      eq(now.rooms.map(r => r.slice(1)), base.rooms.map(r => r.slice(1))));
    await tap(page, '[data-card=climate]');
    await tap(page, '[data-card=vestaboard]');
    now = await page.evaluate(rects);
    check('Climate and Vestaboard trade places, sizes kept, column still 136 to 920', eq(now.vestaboard, [1436, 136, 452, 188]) && eq(now.access, [1436, 340, 452, 156]) &&
      eq(now.status, [1436, 512, 452, 192]) && eq(now.climate, [1436, 720, 452, 200]), JSON.stringify([now.vestaboard, now.access, now.status, now.climate]));
    await tap(page, '[data-card=calendar]');
    await tap(page, '[data-card=sonos]');
    now = await page.evaluate(rects);
    check('Calendar and the Sonos column trade halves', eq(now.calendar, [500, 472, 452, 448]) && eq(now.sonos, [32, 472, 452, 232]) && eq(now.photos, [32, 720, 218, 200]) && eq(now.movies, [266, 720, 218, 200]), JSON.stringify(now));
    check('fixed slots did not move', ['notifications', 'timers', 'school-lunch', 'school-schedule'].every(id => eq(now[id], base[id])));
    await viewAudit(page, 'arrange after four swaps');
    await tap(page, '[data-arrange=undo]');
    now = await page.evaluate(rects);
    check('Undo reverts only the last swap', eq(now.calendar, base.calendar) && eq(now.sonos, base.sonos) && eq(now.vestaboard, [1436, 136, 452, 188]));
    check('nothing is stored before Done', (await stored(page)) === null);
    await tap(page, '[data-arrange=done]');
    arranged = await order(page);
    const saved = JSON.parse(await stored(page));
    check('Done returns Home and stores the order by stable ID', (await view(page)) === 'sample' && saved.v === 1 && saved.layout === 'everyday' && eq(saved.poster, ['photos', 'movies']) &&
      eq(saved.stack, ['vestaboard', 'access', 'status', 'climate']) && eq(saved.half, ['calendar', 'sonos']) && saved.rooms[0] === 'primary' && saved.rooms[8] === 'shed' &&
      (await state(page)).layoutSource === 'saved', JSON.stringify(saved));
    await viewAudit(page, 'home after Done');
    await shot(page, 'day-home-arranged');
    await tap(page, '.rail button:nth-child(1)');
    check('first rail target now opens Primary', (await page.locator('.room h1').innerText()) === 'Primary' && (await page.locator('.rail [aria-current]').getAttribute('data-room')) === 'primary');
    await tap(page, '[data-action=home]');
    await tap(page, '[data-action="open:Vestaboard"]');
    check('a moved card still opens its own detail', (await view(page)) === 'sample:Vestaboard');
    await tap(page, '[data-action=home]');
    await page.reload(); await settle(page);
    check('order survives a reload', eq(await order(page), arranged) && (await state(page)).layoutSource === 'saved');
    await tap(page, '[data-action=theme]');
    check('order survives a theme change', eq(await order(page), arranged));
    await viewAudit(page, 'night home arranged');
    await tap(page, '[data-action=arrange]');
    await tap(page, '[data-card=access]');
    await viewAudit(page, 'night arrange with a selection');
    await shot(page, 'night-arrange-selected');
    await tap(page, '[data-card=status]');
    await tap(page, '[data-arrange=cancel]');
    check('Cancel discards the draft and leaves storage alone', eq(await order(page), arranged) && eq(JSON.parse(await stored(page)), saved) && (await view(page)) === 'sample');
    await tap(page, '[data-action=theme]');
    await tap(page, '[data-action=arrange]');
    await tap(page, '[data-arrange=restore]');
    check('Restore preset shows the Everyday order as a draft', eq(await order(page), baseOrder) && eq(JSON.parse(await stored(page)), saved) && (await controls()).restore === false);
    await tap(page, '[data-arrange=undo]');
    check('Undo brings the saved order back after Restore preset', eq(await order(page), arranged));
    await tap(page, '[data-arrange=done]');
    // Profiles keep separate records.
    await tap(page, '[data-action=review]');
    await tap(page, '[data-action="panel:1"]');
    check('the Kitchen profile has its own untouched preset', eq(await order(page), baseOrder) && /Kitchen · Demo/.test(await page.locator('[data-action=review]').innerText()));
    await viewAudit(page, 'kitchen profile home');
    await tap(page, '[data-action=review]');
    await tap(page, '[data-action=ring]');
    await tap(page, '[data-action=review]');
    await tap(page, '[data-action=reset]');
    check('Reset fixtures returns to Second display and keeps its saved order', eq(await order(page), arranged) && /Second display · Demo/.test(await page.locator('[data-action=review]').innerText()));
    await viewAudit(page, 'home after reset');
    await tap(page, '[data-action=arrange]');
    await tap(page, '[data-arrange=restore]');
    await tap(page, '[data-arrange=done]');
    await page.reload(); await settle(page);
    check('Restore preset then Done persists the preset', eq(await order(page), baseOrder) && eq(await page.evaluate(rects), base));
  });

  // ---------------------------------------------------------------- stored data that cannot be trusted
  await section('corrupt storage', async () => {
    const preset = { cards: ['notifications', 'calendar', 'sonos', 'movies', 'photos', 'timers', 'school-lunch', 'school-schedule', 'climate', 'access', 'status', 'vestaboard'] };
    const good = { v: 1, layout: 'everyday', half: ['calendar', 'sonos'], poster: ['photos', 'movies'], stack: ['climate', 'access', 'status', 'vestaboard'],
      rooms: ['shed', 'front-yard', 'back-yard', 'driveway-garage', 'entrance', 'kitchen-dining', 'living-room', 'study-foyer', 'primary', 'cloffice', 'kids-bedrooms', 'bed-bath-beyond'] };
    const bad = { 'not JSON': '{half', 'null': 'null', 'an array': '[]', 'a string': '"everyday"', 'wrong version': JSON.stringify({ ...good, v: 2 }), 'wrong layout': JSON.stringify({ ...good, layout: 'other' }),
      'duplicate card': JSON.stringify({ ...good, poster: ['movies', 'movies'] }), 'unknown card': JSON.stringify({ ...good, stack: ['climate', 'access', 'status', 'oven'] }),
      'missing room': JSON.stringify({ ...good, rooms: good.rooms.slice(1) }), 'cross-group card': JSON.stringify({ ...good, poster: ['movies', 'climate'] }),
      'non-array group': JSON.stringify({ ...good, half: 'calendar,sonos' }), 'numbers': JSON.stringify({ ...good, poster: [0, 1] }),
      'inherited key': '{"v":1,"layout":"everyday","__proto__":' + JSON.stringify(good) + '}', 'oversized': JSON.stringify({ ...good, pad: 'x'.repeat(5000) }), 'empty': '' };
    for (const [label, value] of Object.entries(bad)) {
      await page.evaluate(([key, text]) => localStorage.setItem(key, text), [KEY, value]);
      await page.reload(); await settle(page);
      const s = await state(page), got = await order(page);
      check(`unreadable record (${label}) falls back to the preset and is cleared`, eq(got.cards, preset.cards) && eq(got.rooms, good.rooms) && s.layoutSource === 'recovered' && (await stored(page)) === null, JSON.stringify(s));
    }
    await viewAudit(page, 'home after an unreadable record');
    await page.evaluate(([key, text]) => localStorage.setItem(key, text), [KEY, JSON.stringify(good)]);
    await page.reload(); await settle(page);
    check('a valid record is accepted', (await state(page)).layoutSource === 'saved' && (await order(page)).cards.indexOf('photos') < (await order(page)).cards.indexOf('movies'));
    await page.evaluate(key => localStorage.removeItem(key), KEY);
  });
  const mainProbe = await page.evaluate(() => window.__probe).catch(() => null);
  await context.close();

  // ---------------------------------------------------------------- storage refused or failing
  for (const [label, init] of [
    ['storage access refused', () => { Object.defineProperty(window, 'localStorage', { configurable: true, get() { throw new DOMException('denied', 'SecurityError'); } }); }],
    ['storage missing', () => { Object.defineProperty(window, 'localStorage', { configurable: true, value: undefined }); }],
    ['storage writes fail', () => { Storage.prototype.setItem = function () { throw new DOMException('full', 'QuotaExceededError'); }; }]]) {
    await section(label, async () => {
      const run = await open(init);
      await run.page.goto(PAGE); await settle(run.page);
      const first = await state(run.page);
      check(`${label}: starts on the preset with no error`, first.view === 'sample' && first.layoutSource === (label === 'storage writes fail' ? 'preset' : 'unavailable') && await run.page.locator('[data-card]').count() === 12, JSON.stringify(first));
      await viewAudit(run.page, label + ' home');
      await tap(run.page, '[data-action=arrange]');
      await tap(run.page, '[data-card=movies]');
      await tap(run.page, '[data-card=photos]');
      await tap(run.page, '[data-arrange=done]');
      const after = await state(run.page), cards = (await order(run.page)).cards;
      check(`${label}: the swap holds for the session and is flagged Not saved`, cards.indexOf('photos') < cards.indexOf('movies') && after.layoutSaved === 'false' && after.layoutSource === 'unavailable' &&
        /Not saved/.test(await run.page.locator('[data-action=arrange]').innerText()), JSON.stringify(after));
      await viewAudit(run.page, label + ' home after Done');
      if (label === 'storage access refused') await shot(run.page, 'day-storage-refused');
      // An order that could not be stored lasts for the page: Reset fixtures and a profile change keep it, one per profile.
      const held = async () => {
        const s = await state(run.page), c = (await order(run.page)).cards;
        return { photosFirst: c.indexOf('photos') < c.indexOf('movies'), accessFirst: c.indexOf('access') < c.indexOf('climate'), saved: s.layoutSaved,
          chip: /Not saved/.test(await run.page.locator('[data-action=arrange]').innerText()), kitchen: /Kitchen · Demo/.test(await run.page.locator('[data-action=review]').innerText()) };
      };
      const options = async action => { await tap(run.page, '[data-action=review]'); await tap(run.page, `[data-action="${action}"]`); return held(); };
      const second = { photosFirst: true, accessFirst: false, saved: 'false', chip: true, kitchen: false };
      const kitchen = { photosFirst: false, accessFirst: true, saved: 'false', chip: true, kitchen: true };
      let got = await options('reset');
      check(`${label}: Reset fixtures keeps the unsaved order and its Not saved flag`, eq(got, second) && (await state(run.page)).layoutSource === 'unavailable', JSON.stringify(got));
      got = await options('panel:1');
      check(`${label}: the Kitchen profile starts on its own preset`, eq(got, { photosFirst: false, accessFirst: false, saved: 'true', chip: false, kitchen: true }), JSON.stringify(got));
      await tap(run.page, '[data-action=arrange]');
      await tap(run.page, '[data-card=climate]');
      await tap(run.page, '[data-card=access]');
      await tap(run.page, '[data-arrange=done]');
      got = await held();
      check(`${label}: Kitchen takes its own unsaved order`, eq(got, kitchen), JSON.stringify(got));
      got = await options('panel:0');
      check(`${label}: switching back to Second display returns its unsaved order, not Kitchen's`, eq(got, second), JSON.stringify(got));
      await tap(run.page, '[data-action=arrange]');
      const draft = (await order(run.page)).cards;
      check(`${label}: Arrange reopens on the unsaved order and says it lasts until reload`, draft.indexOf('photos') < draft.indexOf('movies') &&
        /can’t save, so changes last until reload/.test(await run.page.locator('#arrange-status').innerText()));
      await tap(run.page, '[data-arrange=cancel]');
      got = await options('panel:1');
      check(`${label}: switching to Kitchen again returns Kitchen's unsaved order`, eq(got, kitchen), JSON.stringify(got));
      got = await options('reset');
      check(`${label}: Reset fixtures from Kitchen returns to Second display with its unsaved order`, eq(got, second), JSON.stringify(got));
      await viewAudit(run.page, label + ' home after Reset and a profile round trip');
      await run.page.reload(); await settle(run.page);
      const again = (await order(run.page)).cards;
      check(`${label}: reload returns the preset`, again.indexOf('movies') < again.indexOf('photos'));
      const fresh = { photosFirst: false, accessFirst: false, saved: 'true', chip: false };
      check(`${label}: after reload neither profile holds an unsaved order`, eq(await held(), { ...fresh, kitchen: false }) && eq(await options('panel:1'), { ...fresh, kitchen: true }));
      check(`${label}: no sound or network attempt`, eq(await run.page.evaluate(() => [window.__probe.audio, window.__probe.net, window.__probe.csp.length]), [0, 0, 0]));
      await run.context.close();
    });
  }

  // ---------------------------------------------------------------- other viewports
  await section('viewport scaling', async () => {
    for (const [w, h] of [[1280, 720], [960, 540], [1920, 1200], [2560, 1440], [1024, 768]]) {
      const run = await open(null, { width: w, height: h });
      await run.page.goto(PAGE); await settle(run.page);
      const got = await run.page.evaluate(() => { const r = document.querySelector('#stage').getBoundingClientRect(), m = document.querySelector('#demo-mark').getBoundingClientRect();
        const top = document.elementFromPoint(m.left + m.width / 2, m.top + m.height / 2);
        return { box: [r.left, r.top, r.width, r.height], scroll: document.documentElement.scrollWidth > innerWidth || document.documentElement.scrollHeight > innerHeight, mark: !!top && !!top.closest('#demo-mark') && m.bottom <= innerHeight + 0.5 }; });
      const k = Math.min(w / 1920, h / 1080);
      const fits = Math.abs(got.box[2] - 1920 * k) < 1 && Math.abs(got.box[3] - 1080 * k) < 1 && got.box[0] >= -0.5 && got.box[1] >= -0.5 && got.box[0] + got.box[2] <= w + 0.5 && got.box[1] + got.box[3] <= h + 0.5;
      await tap(run.page, '.rail [data-room=kitchen-dining]');
      const room = await run.page.locator('.room h1').innerText();
      await tap(run.page, '[data-action=arrange]');
      check(`${w}x${h}: whole frame fits at ${k.toFixed(3)}x, demo mark shown, taps land`, fits && !got.scroll && got.mark && room === 'Kitchen & Dining' && (await view(run.page)) === 'arrange', JSON.stringify(got));
      if (w === 1280) await shot(run.page, 'scaled-1280x720-arrange');
      await run.context.close();
    }
  });

  // ---------------------------------------------------------------- other time zone
  await section('time zone', async () => {
    const run = await open(null, { width: 1920, height: 1080 }, 'Asia/Tokyo');
    await run.page.goto(PAGE); await settle(run.page);
    const text = await run.page.locator('.agenda').innerText();
    check('calendar days hold in a Tokyo browser', /Tuesday · Dec 8[\s\S]*Choir rehearsal\s*8:30 pm/.test(text) && !/Wednesday/.test(text), text.replace(/\s+/g, ' '));
    await run.context.close();
  });

  // ---------------------------------------------------------------- other ICU date output
  for (const [label, cfg, timezoneId, sample] of [
    ['day. month. year unpadded', { order: ['day', 'month', 'year'], gap: '. ', pad: false }, 'UTC', '8. 12. 2026'],
    ['month/day/year', { order: ['month', 'day', 'year'], gap: '/', pad: true }, 'Asia/Tokyo', '12/08/2026'],
    ['year/month/day unpadded', { order: ['year', 'month', 'day'], gap: '/', pad: false }, 'Pacific/Auckland', '2026/12/8']]) {
    await section('date output ' + label, async () => {
      const before = errors.length;
      const run = await open(`(${icu})(${JSON.stringify(cfg)})`, { width: 1920, height: 1080 }, timezoneId);
      await run.page.goto(PAGE); await settle(run.page);
      const formatted = await run.page.evaluate(() => new Intl.DateTimeFormat('en-CA', { timeZone: 'America/New_York', year: 'numeric', month: '2-digit', day: '2-digit' }).format(new Date('2026-12-09T01:30:00Z')));
      check(`date output ${label}: the browser formats the New York day as ${sample}`, formatted === sample, formatted);
      const agenda = () => run.page.evaluate(() => ({ days: [...document.querySelectorAll('.agenda .day')].map(d => d.dataset.day), text: document.querySelector('.agenda').innerText.replace(/\s+/g, ' ') }));
      const b = await agenda();
      check(`date output ${label}: calendar B keeps ISO day keys and 8:30 pm New York on Tuesday`, eq(b.days, ['2026-12-07', '2026-12-08']) &&
        /Monday · Dec 7 .*Library pickup 3:30 pm Tuesday · Dec 8 .*Recycling All day .*Piano lesson 4:00 pm .*Choir rehearsal 8:30 pm/.test(b.text) && !/Wednesday/.test(b.text), JSON.stringify(b));
      await tap(run.page, '[data-action=review]');
      await tap(run.page, '[data-action="cal:2"]');
      const c = await agenda();
      check(`date output ${label}: calendar C keeps the date-only entry on Wednesday · Dec 9`, eq(c.days, ['2026-12-07', '2026-12-09']) &&
        /Wednesday · Dec 9 .*Recycling All day .*Soccer practice 3:00 pm/.test(c.text), JSON.stringify(c));
      await tap(run.page, '[data-action="open:Calendar"]');
      const diary = await run.page.evaluate(() => [...document.querySelectorAll('.diary .day')].map(d => d.dataset.day));
      check(`date output ${label}: the Calendar detail lists the same days with no error`, eq(diary, ['2026-12-07', '2026-12-09']) && await run.page.locator('.diary .event').count() === 3 && errors.length === before,
        JSON.stringify(diary) + ' ' + errors.slice(before).join(' | '));
      await run.context.close();
    });
  }

  // ---------------------------------------------------------------- geometry against the reviewed reference
  if (REFERENCE) await section('reference geometry', async () => {
    const run = await open();
    for (const theme of ['day', 'night']) {
      const pair = [];
      for (const url of [PAGE, REF]) {
        await run.page.goto(url); await settle(run.page);
        if (theme === 'night') await tap(run.page, '[data-action=theme]');
        const home = await run.page.evaluate(classRects);
        await tap(run.page, '[data-action="area:5"]');
        const kitchen = await run.page.evaluate(classRects);
        await tap(run.page, '[data-action=home]');
        await tap(run.page, '[data-action="open:Locks"]');
        const locks = await run.page.evaluate(classRects);
        pair.push({ home, kitchen, locks });
      }
      const differs = [];
      for (const screen of Object.keys(pair[0])) for (const sel of Object.keys(pair[0][screen])) {
        if (sel === 'header') continue;
        if (!eq(pair[0][screen][sel], pair[1][screen][sel])) differs.push(screen + ' ' + sel);
      }
      check(`${theme}: cards, rail, room rows and timers sit where b2dea61 puts them`, !differs.length, differs.join(' | '));
      check(`${theme}: header box unchanged`, eq(pair[0].home.header, pair[1].home.header));
    }
    await run.context.close();
  });

  // ---------------------------------------------------------------- totals
  check('no sound was attempted in the main run', mainProbe && mainProbe.audio === 0, JSON.stringify(mainProbe));
  check('no network, worker or window call was attempted', mainProbe && mainProbe.net === 0, JSON.stringify(mainProbe));
  check('no CSP violation in the main run', mainProbe && mainProbe.csp.length === 0, JSON.stringify(mainProbe && mainProbe.csp));
  const foreign = requests.filter(url => url !== PAGE && url !== REF);
  check('the only requests were the document itself (no favicon, no asset)', !foreign.length && !refused.length && requests.length > 0, foreign.slice(0, 5).join(' '));
  check('no page error or console error', !errors.length, errors.slice(0, 5).join(' | '));
  await browser.close();

  const failed = results.filter(r => !r.ok);
  console.log(`\n${results.length - failed.length} passed, ${failed.length} failed · ${shots.length} screenshots in ${OUT}`);
  console.log(`sha256  ${digest}  ${path.basename(FILE)}`);
  process.exit(failed.length ? 1 : 0);
})().catch(error => { console.error('ABORT ' + error.stack); process.exit(2); });
