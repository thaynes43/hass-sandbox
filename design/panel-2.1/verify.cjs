// Run with "nice -n 19 node verify.cjs" and Playwright available to Node.
// --capture writes the review PNGs. One offline tab, sequential checks, muted output.
const assert = require('node:assert/strict');
const { mkdirSync, readFileSync } = require('node:fs');
const { join } = require('node:path');
const { pathToFileURL } = require('node:url');
const { chromium } = require('playwright');

const file = join(__dirname, 'index.html');
const capture = process.argv.includes('--capture');
const out = join(__dirname, 'png');
const screens = ['normal', 'empty', 'loading', 'stale', 'pending', 'error'];
const rooms = ['Shed', 'Front Yard', 'Back Yard', 'Driveway & Garage', 'Entrance', 'Kitchen & Dining',
  'Living Room', 'Study & Foyer', 'Primary', 'Cloffice', 'Kids Bedrooms', 'Bed, Bath, & Beyond'];

async function verify(page) {
  const issues = [];
  page.on('pageerror', error => issues.push(error.message));
  page.on('console', log => { if (log.type() === 'error') issues.push(log.text()); });
  page.on('request', request => {
    if (request.url() !== pathToFileURL(file).href) issues.push('Unexpected request');
  });
  await page.addInitScript(() => {
    window.notes = [];
    const start = OscillatorNode.prototype.start;
    OscillatorNode.prototype.start = function (...args) {
      window.notes.push(this.frequency.value);
      return start.apply(this, args);
    };
    for (const key of ['localStorage', 'sessionStorage', 'indexedDB', 'caches']) {
      Object.defineProperty(window, key, { get() { throw Error('Accessed '+key); } });
    }
  });
  const tap = action => page.locator(`[data-action="${action}"]`).tap({ timeout: 2500 });
  const key = name => page.keyboard.press(name);
  const notes = () => page.evaluate(() => window.notes.splice(0));
  const slot = page.locator('#slot');
  const review = async action => { await tap('review'); await tap(action); };

  // Exercise passive, disabled and active controls at the same viewport size.
  async function inspect(name) {
    const failures = await page.evaluate(() => {
      const errors = [];
      const doc = document.documentElement;
      if (doc.scrollWidth !== 1920 || doc.scrollHeight !== 1080) errors.push('frame');
      for (const el of document.querySelectorAll('button,input,main .card,.sheet,.part,.banner,.tile,.timer')) {
        const {x,y,width,height} = el.getBoundingClientRect();
        const id = el.dataset.action || el.className;
        const scroll=el.closest('.banks');
        if (x<0 || x+width>1920 || (!scroll && (y<0 || y+height>1080))) errors.push(id+' outside');
        if (el.matches('button,input') && (width<64 || height<64)) errors.push(id+' too small');
        if (el.scrollWidth>el.clientWidth+1 || el.scrollHeight>el.clientHeight+1) errors.push(id+' overflow');
      }
      for (const use of document.querySelectorAll('use')) {
        if (!document.querySelector(use.getAttribute('href')) || !use.getBBox().width) errors.push('icon');
      }
      return errors;
    });
    assert.deepEqual(failures, [], name+' '+failures.join(', '));
    assert.deepEqual(issues, []);
  }
  async function shot(name) {
    await inspect(name);
    if (capture) await page.screenshot({ path:join(out, name+'.png') });
  }
  async function fixedRegions() {
    const bounds = await page.evaluate(() => ['#slot','#lunch','.rail'].map(sel => {
      const el = document.querySelector(sel);
      const {x,y,width,height} = el.getBoundingClientRect();
      const hit = document.elementFromPoint(x+width/2,y+height/2);
      return [x,y,width,height,el.contains(hit)];
    }));
    assert.deepEqual(bounds, [[968,136,452,280,true],[968,432,452,315,true],[32,936,1856,120,true]]);
    assert.deepEqual((await page.locator('.rail button').allTextContents()).map(label => label.trim()), rooms);
  }

  await page.goto(pathToFileURL(file).href);
  assert.equal(await page.locator('svg.sprite').count(), 1);
  await shot('day');
  // A and B use the same out-of-order input, except for Tuesday's late rehearsal.
  const fixtures = [
    ['2026-12-09T20:00:00Z','Wednesday only'], ['2026-12-08T21:00:00Z','Afternoon'],
    ['2026-12-07T20:30:00Z','Monday only'], ['2026-12-08T14:00:00Z','Morning']
  ];
  const setEvents = events => page.evaluate(events=>{ m.events=events; draw(); },events);
  const titles = () => page.locator('.event').evaluateAll(rows=>rows.map(el=>el.firstChild.data));
  const expected = ['Monday only','Morning','Afternoon'];
  for (const late of [false,true]) {
    if (late) {
      fixtures.push(['2026-12-09T01:30:00Z','Late rehearsal']);
      expected.push('Late rehearsal');
    }
    await setEvents(fixtures);
    assert.deepEqual(await titles(),expected);
    assert.deepEqual(await page.locator('.day').evaluateAll(days=>days.map(el=>el.dataset.day)),['2026-12-07','2026-12-08']);
    if (late) assert.equal(await page.locator('.event small').last().textContent(),'8:30 pm');
    await tap('open:Calendar');
    assert.deepEqual(await titles(),[...expected,'Wednesday only']);
    await tap('home');
  }
  // C must keep Wednesday even though midnight UTC is Tuesday here.
  await setEvents([['2026-12-09','All-day trip']]);
  assert.equal(await page.locator('.day').getAttribute('data-day'),'2026-12-09');
  assert.equal(await page.locator('.event small').textContent(),'All day');
  // The entire first day can itself exceed the target.
  await setEvents([8,9,10,11].map(hour=>['2026-12-07T'+String(hour).padStart(2,'0')+':00:00Z','Event '+hour]));
  assert.deepEqual(await titles(),['Event 8','Event 9','Event 10','Event 11']);
  await review('busy');
  assert.equal((await titles()).length,7);
  await shot('calendar-overflow');
  await fixedRegions();
  // A finger drag through CDP touch input. Assigning scrollTop would skip the tap and cancel path.
  const dates = page.locator('.dates');
  const last = dates.locator('.event').last();
  const scrollTop = () => dates.evaluate(el=>el.scrollTop);
  const atEnd = () => dates.evaluate(el=>el.scrollHeight-el.scrollTop<=el.clientHeight+1);
  // Entirely inside the scroller and topmost at its own centre.
  const shown = () => last.evaluate(el=>{
    const row=el.getBoundingClientRect(), box=el.closest('.dates').getBoundingClientRect();
    return row.top>=box.top-1 && row.bottom<=box.bottom+1 &&
      el.contains(document.elementFromPoint(row.x+row.width/2,row.y+row.height/2));
  });
  const railState = () => page.locator('.rail').evaluate(el=>el.outerHTML+JSON.stringify(el.getBoundingClientRect()));
  const clicks = () => page.evaluate(()=>window.clicks);
  const cdp = await page.context().newCDPSession(page);
  const finger = (type,x,y) => cdp.send('Input.dispatchTouchEvent',{type,touchPoints:type==='touchEnd'?[]:[{x,y}]});
  async function swipeUp() {
    const {x,y,width,height} = await dates.boundingBox();
    const at=Math.round(x+width/2), from=Math.round(y+height-24), travel=height-48;
    await finger('touchStart',at,from);
    for (let step=1; step<=10; step++) {
      await finger('touchMove',at,Math.round(from-travel*step/10));
      await page.waitForTimeout(20);
    }
    await page.waitForTimeout(150); // Rest before lifting so the release carries no fling.
    await finger('touchEnd');
    for (let step=0; step<12; step++) {
      const before=await scrollTop();
      await page.waitForTimeout(120);
      if (before===await scrollTop()) return;
    }
    assert.fail('Calendar scroll did not settle after touch release');
  }
  await page.evaluate(()=>{ window.clicks=0; addEventListener('click',()=>window.clicks++,true); });
  const railBefore = await railState();
  assert.equal(await last.evaluate(el=>el.firstChild.data+'|'+el.lastChild.textContent),'Choir rehearsal|8:30 pm');
  assert.equal(await last.evaluate(el=>{
    let day=el;
    while (!day.matches('.day')) day=day.previousElementSibling;
    return day.dataset.day;
  }),'2026-12-08');
  assert.equal(await scrollTop(),0);
  assert.equal(await shown(),false,'final Tuesday entry should start below the fold');
  for (let pass=0; pass<3 && !(await atEnd()); pass++) await swipeUp();
  assert.ok(await scrollTop()>0,'touch swipe did not scroll the calendar');
  assert.ok(await atEnd(),'touch swipe did not reach the end');
  assert.equal(await shown(),true,'final Tuesday entry not revealed');
  assert.equal(await clicks(),0,'swipe produced a click');
  assert.equal(await page.evaluate(()=>m.detail),'');
  assert.equal(await page.locator('.diary').count(),0);
  assert.equal((await titles()).length,7);
  assert.equal(await railState(),railBefore);
  assert.equal(await page.evaluate(()=>scrollX+scrollY+document.querySelector('#lunch').scrollTop),0);
  await page.getByText('Earlier events',{exact:false}).waitFor({timeout:1500});
  await shot('calendar-end');
  await fixedRegions();
  // A deliberate tap on that same entry opens the full week.
  const row = await last.boundingBox();
  await page.touchscreen.tap(row.x+row.width/2,row.y+row.height/2);
  await page.locator('.diary').waitFor({timeout:1500});
  assert.equal(await clicks(),1);
  assert.equal(await page.locator('#wide h1').textContent(),'Calendar');
  assert.equal((await titles()).at(-1),'Soccer practice');
  const wednesday = page.locator('.diary .day').last();
  assert.equal(await wednesday.getAttribute('data-day'),'2026-12-09');
  assert.match(await wednesday.textContent(),/^Wednesday · Dec 9/);
  assert.equal(await railState(),railBefore);
  await shot('calendar-detail');
  await review('reset');

  // Lunch follows the supplied instant alone. The browser runs in UTC, so New York noon is explicit.
  const morning = '2026-12-07T12:42:00Z';
  const setNow = now => page.evaluate(now=>{ m.now=now; draw(); },now);
  const lunch = page.locator('#lunch');
  const lunchState = () => page.evaluate(()=>{
    const text = sel => [...document.querySelectorAll(sel)].map(el=>el.textContent.trim());
    return {
      header:text('header .clock,header .clock + div > *'), target:text('#lunch > .line .label')[0],
      meals:[...document.querySelectorAll('#lunch .list .row')].map(el=>[...el.querySelectorAll('small,p')].map(part=>part.textContent)),
      notice:text('#lunch .banner small,#lunch .banner h2,#lunch .banner p')
    };
  });
  const monday = [['Elementary','Tomato soup & grilled cheese'],['Middle school','Teriyaki rice bowl']];
  const tuesday = [['Elementary','Veggie quesadilla'],['Middle school','Baked ziti']];
  const early = ['Published notice','Early release','No lunch served'];
  const closed = ['Published notice','Schools closed','Winter recess'];
  // Instant, header, target, meal rows, notice, capture. 16:59Z and 17:01Z are 11:59 am and 12:01 pm in New York.
  const lunchCases = [
    [morning,['7:42','Monday','December 7'],'Today · Dec 7',monday,[]],
    ['2026-12-07T16:59:00Z',['11:59','Monday','December 7'],'Today · Dec 7',monday,[],'lunch-1159'],
    ['2026-12-07T17:00:00Z',['12:00','Monday','December 7'],'Tomorrow · Dec 8',tuesday,[]],
    ['2026-12-07T17:01:00Z',['12:01','Monday','December 7'],'Tomorrow · Dec 8',tuesday,[],'lunch-1201'],
    ['2026-12-08T01:24:00Z',['8:24','Monday','December 7'],'Tomorrow · Dec 8',tuesday,[]],
    ['2026-12-08T16:59:00Z',['11:59','Tuesday','December 8'],'Today · Dec 8',tuesday,[]],
    ['2026-12-22T16:59:00Z',['11:59','Tuesday','December 22'],'Today · Dec 22',[],['No menu','Not published','Nothing to show for this day']],
    ['2026-12-22T17:01:00Z',['12:01','Tuesday','December 22'],'Tomorrow · Dec 23',[],early],
    ['2026-12-23T16:59:00Z',['11:59','Wednesday','December 23'],'Today · Dec 23',[],early,'lunch-early-release'],
    ['2026-12-23T17:01:00Z',['12:01','Wednesday','December 23'],'Tomorrow · Dec 24',[],closed,'lunch-closure'],
    ['2026-12-24T16:59:00Z',['11:59','Thursday','December 24'],'Today · Dec 24',[],closed]
  ];
  for (const [now,header,target,meals,notice,name] of lunchCases) {
    await setNow(now);
    for (const theme of ['day','night']) {
      assert.equal(await page.evaluate(()=>document.body.classList.contains('night')),theme==='night');
      assert.deepEqual(await lunchState(),{header,target,meals,notice},now+' '+theme);
      assert.equal(await page.evaluate(()=>m.now),now);
      await fixedRegions();
      await inspect('lunch '+now+' '+theme);
      // Dec 7 cases are whole frames. Later dates crop to the card, since the other cards keep the Dec 7 week.
      if (name && meals.length) await shot(name+'-'+theme);
      else if (name && capture) await lunch.screenshot({ path:join(out, name+'-'+theme+'.png') });
      await key('d');
    }
  }
  await review('reset');
  assert.equal(await page.evaluate(()=>m.now),morning);

  await tap('review');
  await inspect('review');
  await tap('state:0');
  for (const theme of ['day','night']) {
    for (const [i, state] of screens.entries()) {
      await tap('state:'+i);
      assert.equal(await page.locator('.part').count(), 10);
      assert.equal(await page.locator('.tabs .button').innerText(), state[0].toUpperCase()+state.slice(1));
      if (theme === 'day') await shot(state);
      else await inspect(theme+' '+state);
    }
    await tap('theme');
  }
  await tap('state:0');
  await tap('switch');
  assert.equal(await page.locator('.switch').getAttribute('aria-checked'), 'false');
  await page.locator('input').press('End');
  assert.equal(await page.locator('output').textContent(), '100%');
  await tap('advance');
  assert.equal(await page.locator('.tabs .button').textContent(), 'Pending');
  await page.getByRole('button',{name:'View sample'}).tap();

  const reference = [];
  for (const panel of ['Kitchen','Other']) {
    if (panel==='Other') await key('p');
    assert.match(await page.locator('header').innerText(), new RegExp(panel));
    for (const count of [0,1,2,3]) {
      await key(String(count));
      await fixedRegions();
      assert.equal(await slot.locator('.timer').count(), count);
      assert.equal(await slot.locator('.countdown').count(), Number(!count));
      const rows = await slot.innerHTML();
      if (panel==='Kitchen') reference.push(rows);
      else assert.equal(rows, reference[count]);
      assert.deepEqual(await notes(), panel==='Kitchen' && count===3 ? [1046.5,1318.5,1568] : []);
      if (panel==='Kitchen' && count<2) await shot('timers-'+count);
    }
    await tap('stop:2');
    assert.equal(await slot.locator('.timer').count(), 2);
    await tap('area:5');
    await key('r');
    assert.equal(await page.locator('#wide h1').textContent(), rooms[5]);
    assert.deepEqual(await notes(), panel==='Kitchen' ? [1046.5,1318.5,1568] : []);
    await fixedRegions();
    if (panel==='Kitchen') {
      await shot('subview');
      await key('d');
      const room=page.locator('.room');
      assert.deepEqual(await room.locator('input').evaluateAll(els=>els.map(el=>el.ariaLabel)),
        ['Kitchen main lights','Island lights','Under cabinet','Sink lights','Dining main light','Cove lights','Table corner','Table wall']);
      assert.deepEqual((await room.locator('.switch').allTextContents()).map(s=>s.trim()),['Chaos light','Night light','Back yard spotlight']);
      for (const group of ['Kitchen shade','Dining shades','Shade 1','Shade 2']) {
        const labels=await room.getByRole('group',{name:group,exact:true}).locator('button').allTextContents();
        assert.deepEqual(labels,group.includes('Dining')||group.includes('Kitchen')?['Tilt Open','Open','Close']:['Open','Stop','Close']);
      }
      const controls=room.locator('input,[data-action^="ask:"]');
      assert.equal(await controls.count(),28);
      for (const state of ['pending','error','normal']) {
        await tap('reply');
        const style=state==='error'?'fail':state;
        assert.ok(await controls.evaluateAll((els,style)=>els.every(el=>
          el.disabled===(style==='pending') && (style==='normal'||el.closest('.'+style))),style));
        await fixedRegions();
        await shot('kitchen-'+state);
      }
      await key('d');
      await tap('ask:Kitchen shade:Open');
      assert.ok(await room.locator('[data-action="ask:Kitchen shade:Close"]').isDisabled());
      await tap('reply');
      await room.getByRole('slider',{name:'Island lights'}).press('End');
      assert.ok(await room.getByRole('slider',{name:'Island lights'}).isDisabled());
      await tap('reply');
    }
    await tap('open:School lunch');
    assert.equal(await page.locator('#wide h1').textContent(), 'School lunch');
    await tap('home');
    await review('count:4');
    assert.match(await slot.innerText(), /Paused/);
    assert.deepEqual(await notes(), []);
    await review('count:5');
    await fixedRegions();
    assert.deepEqual(await notes(), panel==='Kitchen' ? [1046.5,1318.5,1568] : []);
    await tap('stop:2');
    assert.equal(await slot.locator('.countdown').count(), 1);
  }
  await key('p');
  await key('d');
  await key('r');
  // 8:24 pm in New York, already Dec 8 in UTC. The instant, not the theme, moves lunch to tomorrow.
  await setNow('2026-12-08T01:24:00Z');
  assert.equal((await lunchState()).target,'Tomorrow · Dec 8');
  await shot('night');
  await setNow(morning);
  await key('d');
  await key('1');
  await tap('add:0');
  assert.match(await slot.innerText(), /13:08/);
  assert.equal(await slot.locator('progress').getAttribute('value'), '49');
  await tap('cancel:0');
  assert.match(await slot.innerText(), /Cancel\?/);
  await tap('cancel:0');
  assert.equal(await slot.locator('.timer').count(), 0);

  await key('2');
  for (const [i, art] of ['slow','missing','failed'].entries()) {
    const previousArt = await page.locator('.notice .art').evaluate(el => el.outerHTML);
    await review('art:'+(i+1));
    const notice = page.locator('.notice');
    assert.equal(await notice.locator('.art').count(), Number(art==='slow'));
    assert.match(await notice.innerText(), [/Previous artwork/,/No artwork/,/Artwork unavailable/][i]);
    assert.match(await notice.innerText(), /Time for the bus/);
    await shot('art-'+art);
    await tap('next');
    assert.match(await notice.innerText(), /Library day/);
    if (art==='slow') assert.equal(await notice.locator('.art').evaluate(el => el.outerHTML), previousArt);
    await tap('previous');
    await tap('pause');
    assert.equal(await notice.locator('[aria-label="Resume notifications"]').count(), 1);
    await tap('pause');
    await tap('dismiss');
    assert.match(await notice.innerText(), /Library day/);
    assert.match(await notice.innerText(), /1 \/ 2/);
    await tap('next');
    assert.match(await notice.innerText(), /Recycling day/);
    await tap('dismiss');
    await tap('dismiss');
    assert.match(await notice.innerText(), /All caught up/);
    await fixedRegions();
    await review('reset');
  }
  for (const [i, room] of rooms.entries()) {
    await tap('area:'+i);
    assert.equal(await page.locator('#wide h1').textContent(), room);
    await fixedRegions();
    await shot('area-'+i);
    if (i!==1) {
      await tap('reply');
      await inspect(room+' pending');
      await tap('reply');
      await inspect(room+' error');
      await tap('reply');
    }
    if (i===0) {
      assert.equal(await page.locator('.room .switch').count(),4);
      assert.equal(await page.locator('.room small').filter({hasText:/ W$/}).count(),3);
    }
    if (i===1) {
      const lights=page.locator('.yard button');
      assert.equal(await lights.count(),19);
      assert.ok(await lights.evaluateAll(els=>els.every(el=>{
        const {x,y}=el.getBoundingClientRect();
        return document.elementFromPoint(x+32,y+32)===el;
      })));
      await tap('lamp:0');
      assert.equal(await lights.first().getAttribute('aria-pressed'),'false');
      await lights.first().click({delay:550});
      assert.equal(await lights.first().getAttribute('aria-pressed'),'false');
      assert.match(await page.locator('.room').innerText(),/Light 1 · Off/);
    }
    if ([4,8,9,11].includes(i)) {
      const label=i===9?'Shade':'Bath shade';
      assert.deepEqual(await page.getByRole('group',{name:label,exact:true}).locator('button').allTextContents(),['Open','Stop','Close']);
    }
    if (i===6) assert.equal(await page.locator('.room input').count(),6);
    if (i===8) {
      await page.locator('.banks').evaluate(el=>el.scrollTop=el.scrollHeight);
      await shot('primary-lower');
      await fixedRegions();
    }
  }
  // Simulate a blocked audio device. Neither review navigation nor Stop may be obscured.
  await page.evaluate(() => { AudioContext.prototype.createGain = () => { throw Error('Audio unavailable'); }; });
  await key('r');
  await inspect('sound fallback');
  assert.equal(await page.locator('[data-action=sound]').count(), 1);
  await tap('stop:2');
  assert.equal(await page.locator('[data-action=sound]').count(), 0);
  await tap('home');
  for (const title of ['Calendar','Movies','Photos','Music Assistant','School lunch','School schedule',
    'CCTV','Health checks','Climate','Garage','Locks','Vestaboard','Countdown']) {
    if (title==='Countdown') await key('0');
    await tap('open:'+title);
    assert.equal(await page.locator('#wide h1').textContent(), title);
    await inspect(title);
    if (title==='Garage') {
      await shot('garage');
      assert.equal(await page.locator('.room .art').count(),1);
      for (const bay of ['Bay 1','Bay 2']) {
        const controls=page.getByRole('group',{name:bay});
        assert.deepEqual(await controls.locator('button').allTextContents(),['Close','Stop','Open']);
        await tap('ask:'+bay+':Open');
        assert.match(await controls.innerText(),/Pending/);
      }
    }
    if (title==='Locks') {
      await shot('locks');
      assert.equal(await page.locator('[data-action^="lock:"]').count(),8);
      assert.match(await page.locator('.room').innerText(),/Unlocked · Expected/);
      await tap('lock:0:Unlock');
      await tap('lock:3:Lock');
      assert.equal(await page.locator('.room button:disabled').count(),4);
      assert.deepEqual(await page.locator('[role=status]').allTextContents(),['Unlocking…','','','Locking…']);
      await page.evaluate(()=>{ lockSnapshot(59); draw(); });
      assert.equal(await page.locator('.room button:disabled').count(),4);
      await shot('locks-pending');
      await tap('timeout');
      await shot('locks-error');
      assert.match(await page.locator('[data-action="open:Locks"]').innerText(),/Check Front & Mudroom/);
      assert.deepEqual(await page.locator('[role=status]').allTextContents(),['Unlock failed after 60 s','','','Lock failed after 60 s']);
      assert.equal(await page.locator('.room button:disabled').count(),0);
      await tap('lock:3:Lock');
      assert.equal(await page.locator('[role=status]').last().textContent(),'Locking…');
      await tap('clear');
    }
    if (title==='Climate') {
      await shot('climate');
      assert.equal(await page.locator('.room .tile').count(),8);
      for (const zone of [0,1]) {
        for (const mode of ['Off','Heat','Cool','Auto']) {
          await tap('mode:'+zone+':'+mode);
          assert.equal(await page.locator('.modes').nth(zone).locator('[aria-pressed=true]').textContent(),mode);
        }
        await tap('up:'+zone);
        assert.equal(await page.locator('.climate small').nth(zone).textContent(),'Set to '+(72-zone*2)+'°');
        await tap('down:'+zone);
      }
    }
    await fixedRegions();

    await tap('home');
  }
  assert.deepEqual(issues, []);
  console.log('Passed calendar A/B/C, touch swipe and tap on overflow, lunch noon cutoff and notice days in both themes, 6 sheet states, 12 areas, Kitchen controls, Home details, timer parity, muted chime routing, fixed bounds and artwork cases.');
}

(async () => {
  const html = readFileSync(file,'utf8');
  assert.ok(Buffer.byteLength(html) < 64*1024);
  assert.doesNotMatch(html, /https?:|@import|@font-face|animation:|box-shadow|filter:|fetch\(/);
  // Dates come from supplied instants, never the wall clock, and lunch never reads the theme.
  assert.doesNotMatch(html, /Date\.now|new Date\(\)/);
  assert.doesNotMatch(html.match(/function schools\(\) \{[^]*?\n\}/)[0], /dark|night/);
  if (capture) mkdirSync(out,{recursive:true});
  const browser = await chromium.launch({ args:['--mute-audio'] });
  try {
    console.log('Desktop Chromium',browser.version());
    await verify(await browser.newPage({
      timezoneId:'UTC', viewport:{width:1920,height:1080}, deviceScaleFactor:1, offline:true,
      hasTouch:true, reducedMotion:'reduce'
    }));
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode=1; });
