// Headless screenshots of the console preview harness, over the DevTools
// protocol, with no library: Node's own WebSocket and child_process.
//
//   node tests/console_harness/shoot.mjs --browser <path to a Chromium binary>
//        --base http://127.0.0.1:3460 --out <dir> --scratch <existing scratch dir>
//        [--states healthy,stale,down,unknown,empty,unreachable]
//        [--sizes 1440x900,1024x768,768x1024,390x844] [--motion reduced|full]
//        [--wait 4500] [--prefix before] [--path /] [--perf <idle seconds>]
//        [--mask '<selector list hidden before capture>'] [--header long|short]
//        [--tour 1440x900]  (observatory checks after the shots; see runTour)
//        [--views record,system,...]  (also capture these observatory views)
//        [--theme light|dark]  (set the page theme before the capture)
//        [--obs-motion live|calm|reduced]  (the observatory's motion setting, S6)
//        [--contrast 1]  (a rendered contrast audit of every --views shot)
//        [--narrow 1]  (S7: first screen, targets, cut text and the hidden terminal, at 900 wide and under)
//        [--narrow-tour 390x844]  (S7: the narrow tour; see runNarrowTour)
//        [--stored-layout classic|observatory]  (S9: remember this layout in the
//            origin's storage, then load --path afresh, as a returning reader)
//        [--expect-layout classic|observatory|none]  (S9: stop the run if any
//            shot is drawn in another layout; none = no layout attribute, as at
//            the earlier console, which has no layout.js)
//
// The layout. Since S9 the console's default is the observatory, so a bare
// --path / on a fresh profile draws the OBSERVATORY. Every caller says which
// layout it wants: --path '/?layout=classic' or '/?layout=observatory' (the
// address also remembers it), or --stored-layout. Every shot records the
// layout it was drawn in (field `layout`, also printed on its log line), and
// the two tours stop at once unless their page is in the observatory.
//
// Containment, all of it in this file so a reader can check it:
//   * the browser is started by its binary path (never `open`), with its own
//     --user-data-dir, so no real profile and no running browser is touched;
//   * every host but 127.0.0.1 resolves to nothing and every non-loopback
//     request goes to a dead proxy (127.0.0.1:9), so the page and the browser
//     can reach only the harness;
//   * --use-mock-keychain and --password-store=basic keep it off the Keychain;
//   * it is stopped by the PID this script started, and by nothing broader;
//   * every request the page made is written to the report, with a count of any
//     that went anywhere but the harness;
//   * the profile folder is made here (mkdtemp, mode 0700) inside --scratch and
//     removed at the end; no caller-chosen profile path is accepted;
//   * the debugging port must be an integer in 1025..65535 whose listening
//     socket belongs to the browser this script spawned (its process tree, by
//     lsof); the script makes its OWN blank page target (PUT /json/new) and
//     attaches only to that target's id: /json/list (read only from 127.0.0.1
//     on that port) must hold exactly one target with that id, at about:blank,
//     and every debugger address used must be ws://127.0.0.1:<that port>/...;
//     no other target is attached to, read or closed (a browser may open its
//     own pages, as a desktop browser's own profile may open its own pages);
//   * the page is navigated only to http://127.0.0.1:<harness port><path>.
//   Anything else stops the run.
//
// Test-only. Nothing here is served or deployed.

import { spawn, execFileSync } from 'node:child_process';
import { mkdirSync, mkdtempSync, chmodSync, readFileSync, writeFileSync, existsSync, statSync, realpathSync, rmSync } from 'node:fs';
import { join, isAbsolute } from 'node:path';

function args() {
  const a = process.argv.slice(2);
  const o = {
    states: 'healthy,stale,down,unknown,empty,unreachable',
    sizes: '1440x900,1024x768,768x1024,390x844',
    motion: 'reduced',
    wait: 4500,
    prefix: 'before',
    path: '/',
  };
  for (let i = 0; i < a.length; i += 2) o[a[i].replace(/^--/, '')] = a[i + 1];
  for (const k of ['browser', 'base', 'out', 'scratch']) {
    if (!o[k]) throw new Error(`--${k} is required`);
  }
  o.wait = Number(o.wait);
  return o;
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const BROWSER_FLAGS = (profile) => [
  '--headless=new',
  `--user-data-dir=${profile}`,
  '--remote-debugging-port=0',
  '--remote-debugging-address=127.0.0.1',
  '--no-first-run',
  '--no-default-browser-check',
  '--disable-background-networking',
  '--disable-component-update',
  '--disable-sync',
  '--disable-extensions',
  '--disable-default-apps',
  '--disable-client-side-phishing-detection',
  '--disable-domain-reliability',
  '--metrics-recording-only',
  '--use-mock-keychain',
  '--password-store=basic',
  '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1',
  '--proxy-server=127.0.0.1:9',
  '--hide-scrollbars',
  '--mute-audio',
  'about:blank',
];

function processTree(rootPid) {
  const rows = execFileSync('/bin/ps', ['-A', '-o', 'pid=,ppid='], { encoding: 'utf8' })
    .trim().split('\n').map((l) => l.trim().split(/\s+/).map(Number));
  const out = new Set([rootPid]);
  let grew = true;
  while (grew) {
    grew = false;
    for (const [pid, ppid] of rows) if (out.has(ppid) && !out.has(pid)) { out.add(pid); grew = true; }
  }
  return [...out];
}

function fail(msg) { throw new Error(`refusing to go on: ${msg}`); }

// The pids that hold a LISTEN socket on 127.0.0.1:<port>, by lsof.
function listenersOn(port) {
  try {
    const out = execFileSync('/usr/sbin/lsof', ['-nP', `-iTCP@127.0.0.1:${port}`, '-sTCP:LISTEN', '-Fp'], { encoding: 'utf8' });
    return out.split('\n').filter((l) => /^p\d+$/.test(l)).map((l) => Number(l.slice(1)));
  } catch (_) {
    return [];
  }
}

function validatedPort(text) {
  const raw = String(text).trim();
  if (!/^\d{1,5}$/.test(raw)) fail(`the debugging port is not an integer: ${JSON.stringify(raw.slice(0, 20))}`);
  const port = Number(raw);
  if (!Number.isInteger(port) || port < 1025 || port > 65535) fail(`the debugging port ${port} is outside 1025..65535`);
  return port;
}

// A debugger address is usable only if it is ws://127.0.0.1:<the validated port>/<path>.
function checkedWs(text, port, path) {
  let u;
  try { u = new URL(String(text)); } catch (_) { fail('a debugger address does not parse'); }
  if (u.protocol !== 'ws:' || u.hostname !== '127.0.0.1' || u.port !== String(port)) {
    fail(`a debugger address is not ws://127.0.0.1:${port}/...: ${u.protocol}//${u.hostname}:${u.port}`);
  }
  if (path && u.pathname !== path) fail(`a debugger address has path ${u.pathname}, expected ${path}`);
  return u.href;
}

// The only origin the page may be sent to: the harness, on 127.0.0.1.
function harnessTarget(base, path) {
  let b;
  try { b = new URL(base); } catch (_) { fail(`--base does not parse: ${base}`); }
  if (b.protocol !== 'http:' || b.hostname !== '127.0.0.1' || !/^\d+$/.test(b.port) || (b.pathname !== '/' && b.pathname !== '')) {
    fail(`--base must be http://127.0.0.1:<port>: ${base}`);
  }
  if (b.port === '3435') fail('--base is the live console port 3435; the harness never runs there');
  if (typeof path !== 'string' || !path.startsWith('/') || path.startsWith('//')) fail(`--path must start with one /: ${path}`);
  const url = new URL(path, b.origin);
  if (url.origin !== b.origin) fail(`--path leaves the harness origin: ${path}`);
  return { origin: b.origin, port: b.port, url: url.href };
}

function tcpOf(pids) {
  try {
    return execFileSync('/usr/sbin/lsof', ['-nP', '-a', '-iTCP', '-p', pids.join(',')], { encoding: 'utf8' });
  } catch (e) {
    return (e.stdout || '') + `\n[lsof exit ${e.status}: no TCP sockets matched, or lsof refused]`;
  }
}

class CDP {
  constructor(url) { this.url = url; this.id = 0; this.pending = new Map(); this.handlers = []; }
  open() {
    return new Promise((resolve, reject) => {
      this.ws = new WebSocket(this.url);
      this.ws.onopen = () => resolve();
      this.ws.onerror = (e) => reject(new Error('websocket error ' + (e.message || '')));
      this.ws.onmessage = (m) => {
        const msg = JSON.parse(typeof m.data === 'string' ? m.data : m.data.toString());
        if (msg.id && this.pending.has(msg.id)) {
          const { res, rej } = this.pending.get(msg.id);
          this.pending.delete(msg.id);
          msg.error ? rej(new Error(JSON.stringify(msg.error))) : res(msg.result);
        } else if (msg.method) {
          for (const h of this.handlers) h(msg);
        }
      };
    });
  }
  send(method, params = {}) {
    const id = ++this.id;
    this.ws.send(JSON.stringify({ id, method, params }));
    return new Promise((res, rej) => this.pending.set(id, { res, rej }));
  }
  on(h) { this.handlers.push(h); }
  close() { try { this.ws.close(); } catch (_) { /* gone */ } }
}

// ── The observatory tour (Console V3 S2/S3 checks) ─────────────────────────
// On the healthy state, at one size, with window focus emulated (a headless
// page has none, and the console posts an unforced resize only while its
// window has focus, so without this a zero would prove nothing):
//   1. positive control: one A+ click must send exactly one /hq/resize;
//   2. a tour of every view and back: zero /hq/resize, zero /hq/start, the
//      same Terminal object, the stream still open, the sequence unchanged;
//   3. the keyboard: arrows move along the rail, Enter chooses, the focused
//      button shows an outline, a single letter changes nothing;
//   4. focus mode from another view returns to Overview and back;
//   5. a layout round trip (observatory -> classic -> observatory) puts the
//      moved panels back in their classic places and returns them, with the
//      same Terminal object. Resizes there are expected and only counted.
async function runTour(cdp, o, target, report) {
  const [w, h] = o.tour.split('x').map(Number);
  if (!w || !h) fail('--tour must be WIDTHxHEIGHT');
  const ev = async (expression, awaitPromise = false) => (await cdp.send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise })).result.value;
  const resizes = () => report.posts.filter((x) => x === 'POST /hq/resize').length;
  const starts = () => report.posts.filter((x) => x === 'POST /hq/start').length;
  const key = async (k, code, vk, modifiers = 0, text) => {
    await cdp.send('Input.dispatchKeyEvent', { type: 'keyDown', key: k, code, windowsVirtualKeyCode: vk, modifiers, text });
    await cdp.send('Input.dispatchKeyEvent', { type: 'keyUp', key: k, code, windowsVirtualKeyCode: vk, modifiers });
  };
  const out = { size: o.tour, steps: {} };
  await cdp.send('Emulation.setDeviceMetricsOverride', { width: w, height: h, deviceScaleFactor: 1, mobile: w < 800 });
  await cdp.send('Emulation.setFocusEmulationEnabled', { enabled: true });
  await fetch(`${target.origin}/__harness/state?set=healthy`);
  await cdp.send('Page.navigate', { url: target.url });
  await sleep(o.wait);
  await ev('window.__t0 = hq.term; window.__seq0 = hq.lastSeq; true');
  out.layout = await ev('document.documentElement.dataset.layout');
  if (out.layout !== 'observatory') fail(`the tour is an observatory check, but its page loaded in layout ${out.layout}; give --path '/?layout=observatory'`);

  let r0 = resizes();
  await ev("document.getElementById('hq-font-up').click(); true");
  await sleep(900);
  const control = resizes() - r0;
  await ev("document.getElementById('hq-font-down').click(); true");
  await sleep(900);
  out.steps.positive_control = { resizes_after_one_font_click: control, pass: control === 1 };

  await sleep(800);
  r0 = resizes();
  const s0 = starts();
  const seen = [];
  for (const v of ['mesh', 'governance', 'record', 'system', 'overview']) {
    await ev(`document.querySelector('.obs-nav[data-view=${v}]').click(); true`);
    await sleep(700);
    seen.push(await ev(`({ view: document.documentElement.dataset.view,
      workroom: getComputedStyle(document.querySelector('.col-center')).display,
      host: document.getElementById('hq-term').clientWidth + 'x' + document.getElementById('hq-term').clientHeight })`));
  }
  await sleep(800);
  const term = await ev('({ same: window.__t0 === hq.term, open: !!hq.es && hq.es.readyState === 1, seq: hq.lastSeq === window.__seq0 })');
  out.steps.view_tour = {
    views: seen, resizes: resizes() - r0, starts: starts() - s0, ...term,
    pass: resizes() - r0 === 0 && starts() - s0 === 0 && term.same && term.open && term.seq
      && seen.every((x, i) => x.view === ['mesh', 'governance', 'record', 'system', 'overview'][i])
      && seen.slice(0, 4).every((x) => x.workroom === 'none') && seen[4].workroom !== 'none',
  };

  await ev("document.querySelector('.obs-nav[aria-current=page]').focus(); true");
  await key('ArrowDown', 'ArrowDown', 40);
  const afterArrow = await ev('document.activeElement && document.activeElement.dataset.view');
  const outline = await ev('getComputedStyle(document.activeElement).outlineStyle');
  await key('Enter', 'Enter', 13, 0, '\r');
  await sleep(300);
  const afterEnter = await ev('document.documentElement.dataset.view');
  await ev('document.activeElement.blur(); document.body.focus(); true');
  await key('m', 'KeyM', 77, 0, 'm');
  await sleep(300);
  const afterLetter = await ev('document.documentElement.dataset.view');
  out.steps.keyboard = { after_arrow_focus: afterArrow, focus_outline: outline, after_enter_view: afterEnter, after_letter_m_view: afterLetter,
    pass: afterArrow === 'mesh' && outline !== 'none' && afterEnter === 'mesh' && afterLetter === 'mesh' };

  await ev("document.querySelector('.obs-nav[data-view=system]').click(); true");
  await sleep(400);
  await key('F', 'KeyF', 70, 2 | 8);
  await sleep(500);
  const inFocus = await ev("({ focus: document.body.classList.contains('hq-focus'), view: document.documentElement.dataset.view })");
  await key('F', 'KeyF', 70, 2 | 8);
  await sleep(500);
  const outFocus = await ev("document.body.classList.contains('hq-focus')");
  out.steps.focus_mode = { from_system: inFocus, left_again: !outFocus, pass: inFocus.focus && inFocus.view === 'overview' && !outFocus };

  r0 = resizes();
  const where = `({ layout: document.documentElement.dataset.layout,
      strip_parent: document.getElementById('attention-strip').parentElement.className,
      running_parent: document.querySelector('section.panel-running').parentElement.className,
      same_term: window.__t0 === hq.term })`;
  await ev("document.querySelector('.obs-rail-switch').click(); true");
  await sleep(900);
  const asClassic = await ev(where);
  await ev("document.getElementById('layout-switch').click(); true");
  await sleep(900);
  const asObs = await ev(where);
  out.steps.layout_round_trip = { classic: asClassic, observatory_again: asObs, resizes_counted: resizes() - r0,
    pass: asClassic.layout === 'classic' && asClassic.strip_parent === 'shell' && /col-a/.test(asClassic.running_parent)
      && asObs.layout === 'observatory' && asObs.strip_parent === 'obs-right-body' && asObs.running_parent === 'obs-right-body'
      && asClassic.same_term && asObs.same_term };
  // 6. Every panel is reachable: visible in at least one view.
  const allPanels = await ev("Array.from(document.querySelectorAll('section.panel')).map((x) => x.getAttribute('aria-labelledby')).sort()");
  const shownIn = {};
  for (const v of ['overview', 'mesh', 'governance', 'record', 'system']) {
    await ev(`document.querySelector('.obs-nav[data-view=${v}]').click(); true`);
    await sleep(500);
    shownIn[v] = await ev("Array.from(document.querySelectorAll('section.panel')).filter((x) => x.getClientRects().length > 0).map((x) => x.getAttribute('aria-labelledby'))");
  }
  const reached = new Set(Object.values(shownIn).flat());
  const missing = allPanels.filter((x) => !reached.has(x));
  out.steps.every_panel_reachable = { panels: allPanels.length, shown_in: shownIn, never_shown: missing, pass: missing.length === 0 };

  // 7. On the unknown state, every panel whose source is null says so, in
  //    whichever view holds it (never a value, never a calm zero).
  const NULL_SOURCE_PANELS = { 'h-spi': 'spiral', 'h-mir': 'self_model', 'h-grd': 'guardian', 'h-thr': 'open_threads',
    'h-arr': 'arrival_gate', 'h-lin': 'lineage', 'h-oti': 'open_threads_index', 'h-run': 'running',
    'h-gov': 'governance', 'h-seats': 'seats', 'obs-h-govsum': 'governance' };
  await fetch(`${target.origin}/__harness/state?set=unknown`);
  await cdp.send('Page.navigate', { url: target.url });
  await sleep(o.wait);
  const said = {};
  for (const v of ['overview', 'mesh', 'governance', 'record', 'system']) {
    await ev(`document.querySelector('.obs-nav[data-view=${v}]').click(); true`);
    await sleep(500);
    Object.assign(said, await ev(`(() => { const out = {};
      for (const id of ${JSON.stringify(Object.keys(NULL_SOURCE_PANELS))}) {
        const sec = document.querySelector('section[aria-labelledby="' + id + '"]');
        if (!sec || !sec.getClientRects().length) continue;
        out[id] = !!sec.querySelector('.panel-missing, .obs-gov-line.is-missing');
      } return out; })()`));
  }
  const silent = Object.keys(NULL_SOURCE_PANELS).filter((id) => said[id] !== true);
  out.steps.unknown_sources_said = { checked: said, not_saying_it: silent, pass: silent.length === 0 };

  // 8. Still on the unknown state: no panel whose source is missing or unknown
  //    says a calm word or shows a green state. The panels: the null-source
  //    ones above; WATCHMAN (status "unknown", no sweeps); SERVICES and BRIDGE
  //    LATENCY (every endpoint "unknown"); the HQ panel (hq_panel null); and
  //    the header's urgent pill and the NEEDS A LOOK strip (both sources
  //    unmeasured). Calm words are whole words, any case, in the text a reader
  //    sees (innerText: hidden text neither counts nor hides a hit). Green is a
  //    visible element with an is-ok or is-up class, or whose colour, fill,
  //    stroke or background is the page's own --up colour. And (item D) no
  //    element whose own words say unknown is tinted mint, gold or red.
  //    ONE NAMED EXCLUSION from the colour test: BRIDGE LATENCY's two charts
  //    (#latency-chart, #throughput-chart) draw the page's OWN client-timed
  //    round trips to /snapshot.json (app.js state.latencyBuf and
  //    throughputBuf). The browser measures those itself, the console did
  //    answer, so their teal is a measurement, not a calm word about the
  //    unknown source. Their words are still checked.
  const CALM = 'quiet|ok|clear|healthy|operational|agree';
  const UNKNOWN_PANELS = [...Object.keys(NULL_SOURCE_PANELS), 'h-wm', 'h-svc', 'h-lat', 'h-hq', 'obs-h-meshmap'];
  const calm = {};
  for (const v of ['overview', 'mesh', 'governance', 'record', 'system']) {
    await ev(`document.querySelector('.obs-nav[data-view=${v}]').click(); true`);
    await sleep(500);
    Object.assign(calm, await ev(`(() => { const out = {};
      const re = new RegExp('\\\\b(${CALM})\\\\b', 'gi');
      const probe = document.createElement('span'); probe.style.color = 'var(--up)'; document.body.appendChild(probe);
      const up = getComputedStyle(probe).color;
      probe.style.color = 'var(--degraded)'; const gold = getComputedStyle(probe).color;
      probe.style.color = 'var(--down)'; const red = getComputedStyle(probe).color; probe.remove();
      const unknownWords = /\\b(unavailable|unknown|unmeasured|not measured|blind|no data)\\b/i;
      const look = (key, node) => {
        if (!node || !node.getClientRects().length) return;
        const words = (node.innerText.match(re) || []).map((w) => w.toLowerCase());
        const green = [];
        for (const e of [node, ...node.querySelectorAll('*')]) {
          if (!e.getClientRects().length) continue;
          const cs = getComputedStyle(e);
          if (cs.visibility === 'hidden' || cs.display === 'none') continue;
          const cls = String(e.className && e.className.baseVal !== undefined ? e.className.baseVal : e.className);
          const byClass = /(^|\\s)is-(ok|up)(\\s|$)/.test(cls);
          const ownRoundTrips = !!e.closest('#latency-chart, #throughput-chart');
          const byColour = !ownRoundTrips && [cs.color, cs.fill, cs.stroke, cs.backgroundColor].includes(up)
            && (e.childElementCount === 0 || e.namespaceURI === 'http://www.w3.org/2000/svg');
          if (byClass || byColour) green.push((e.id ? '#' + e.id : e.tagName.toLowerCase() + '.' + cls.split(' ')[0]) + (byClass ? ' [class]' : ' [colour]'));
        }
        // Item D: a word that says "unknown" is neutral, never mint, gold or red.
        const tinted = [];
        for (const e of [node, ...node.querySelectorAll('*')]) {
          if (e.childElementCount || !e.getClientRects().length) continue;
          const t = (e.textContent || '').trim();
          if (!t || !unknownWords.test(t)) continue;
          const c = getComputedStyle(e).color;
          if (c === up || c === gold || c === red) tinted.push(t.slice(0, 50) + ' [' + (c === up ? 'mint' : c === gold ? 'gold' : 'red') + ']');
        }
        out[key] = { words, green: green.slice(0, 8), tinted: tinted.slice(0, 8) };
      };
      for (const id of ${JSON.stringify(UNKNOWN_PANELS)}) look(id, document.querySelector('section[aria-labelledby="' + id + '"]'));
      look('urgent-pill', document.getElementById('obs-urgent'));
      look('attention-strip', document.getElementById('attention-strip'));
      return out; })()`));
  }
  const calmHits = Object.entries(calm).filter(([, x]) => x.words.length || x.green.length || x.tinted.length);
  out.steps.unknown_no_calm_word = { checked: calm, hits: Object.fromEntries(calmHits), pass: calmHits.length === 0 };

  // 9. The header's urgent pill (item B): on the unknown state it says
  //    "unmeasured" and shows no digit; on the healthy state it shows a number.
  //    Both times its title and accessible name say what it counts.
  const pill = `(() => { const b = document.getElementById('obs-urgent');
    return { shown: !!b && !b.hidden && b.getClientRects().length > 0, text: b ? b.innerText : null,
      title: b ? b.title : null, aria: b ? b.getAttribute('aria-label') : null }; })()`;
  const pillUnknown = await ev(pill);
  await fetch(`${target.origin}/__harness/state?set=healthy`);
  await cdp.send('Page.navigate', { url: target.url });
  await sleep(o.wait);
  const pillHealthy = await ev(pill);
  const says = (p) => /^Urgent = open halts \+ open honk signals/.test(p.title || '');
  out.steps.urgent_pill = { unknown: pillUnknown, healthy: pillHealthy,
    pass: pillUnknown.shown && /unmeasured/.test(pillUnknown.text) && !/\d/.test(pillUnknown.text)
      && says(pillUnknown) && /unmeasured/.test(pillUnknown.aria || '')
      && pillHealthy.shown && /^\d+\s+urgent$/.test(pillHealthy.text.trim()) && says(pillHealthy) && /\d+ urgent/.test(pillHealthy.aria || '') };
  await fetch(`${target.origin}/__harness/state?set=healthy`);

  // 10. The launcher's address (item C). With Chronicle (view "record")
  //     remembered, `/?layout=observatory&start=hq` opens on Overview with the
  //     Workroom showing and leaves the remembered view as it was; an ordinary
  //     load then returns to it. The DEMO terminal is running, so the page has
  //     no reason to POST /hq/start (and the harness would refuse it).
  const opened = `({ view: document.documentElement.dataset.view,
    workroom: getComputedStyle(document.querySelector('.col-center')).display,
    host: document.getElementById('hq-term').clientWidth + 'x' + document.getElementById('hq-term').clientHeight,
    remembered: localStorage.getItem('ss-view'), address: location.search })`;
  await ev("localStorage.setItem('ss-view', 'record'); true");
  const st0 = starts();
  await cdp.send('Page.navigate', { url: `${target.origin}/?layout=observatory&start=hq` });
  await sleep(o.wait);
  const launched = await ev(opened);
  await cdp.send('Page.navigate', { url: target.url });
  await sleep(o.wait);
  const ordinary = await ev(opened);
  out.steps.launcher_opens_overview = { launched, ordinary, starts: starts() - st0,
    pass: launched.view === 'overview' && launched.workroom !== 'none' && !/^0x|x0$/.test(launched.host)
      && launched.remembered === 'record' && !/start=/.test(launched.address)
      && ordinary.view === 'record' && starts() - st0 === 0 };
  await ev("localStorage.setItem('ss-view', 'overview'); true");

  // 11. Mesh (S4). Healthy: one node per endpoint and per registered seat, as
  //     the snapshot has them, and no line, path or polyline anywhere in the
  //     mesh; the keyboard moves along the nodes and selects with Enter and
  //     Space; the focused node and the selection survive a poll (the nodes
  //     are updated in place); the detail says "not measured" for what the
  //     payload lacks. Unknown: services say unknown, none is tinted as ok,
  //     and the missing registry says so.
  await cdp.send('Page.navigate', { url: target.url });
  await sleep(o.wait);
  await ev("document.querySelector('.obs-nav[data-view=mesh]').click(); true");
  await sleep(500);
  const meshCount = await ev(`(() => { const s = state.lastSnapshot;
    return { expected_svc: s.connectivity.endpoints.length, expected_seat: s.seats.seats.length,
      svc: document.querySelectorAll('.obs-mesh-node.obs-mesh-svc').length,
      seat: document.querySelectorAll('.obs-mesh-node.obs-mesh-seat').length,
      lines: document.querySelectorAll('.obs-mesh line, .obs-mesh path, .obs-mesh polyline, .obs-mesh svg').length,
      topology_shown: document.getElementById('topology').getClientRects().length > 0 }; })()`);
  await ev("document.querySelector('.obs-mesh-node').focus(); true");
  await key('ArrowRight', 'ArrowRight', 39);
  const second = await ev("document.activeElement.dataset.key || null");
  await key('Enter', 'Enter', 13, 0, '\r');
  await sleep(300);
  await ev('window.__node = document.activeElement; true');
  const picked = await ev(`({ pressed: document.activeElement.getAttribute('aria-pressed'),
    title: (document.querySelector('.obs-mesh-title') || {}).textContent || null,
    absent: (document.querySelector('.obs-mesh-absent') || {}).textContent || '' })`);
  await sleep(3800);  // past one 3 s poll
  const afterPoll = await ev(`({ same_focus: document.activeElement === window.__node,
    still_pressed: window.__node.getAttribute('aria-pressed'), polls: !!state.lastSnapshot })`);
  await key('End', 'End', 35);
  await key(' ', 'Space', 32, 0, ' ');
  await sleep(300);
  const seatPick = await ev(`({ key: document.activeElement.dataset.key, kind: (document.querySelector('.obs-mesh-kind') || {}).textContent || null,
    pressed: document.activeElement.getAttribute('aria-pressed') })`);
  await fetch(`${target.origin}/__harness/state?set=unknown`);
  await cdp.send('Page.navigate', { url: target.url });
  await sleep(o.wait);
  await ev("document.querySelector('.obs-nav[data-view=mesh]').click(); true");
  await sleep(500);
  const meshUnknown = await ev(`({ words: Array.from(document.querySelectorAll('.obs-mesh-svc .obs-mesh-word')).map((x) => x.textContent),
    ok_tinted: document.querySelectorAll('.obs-mesh-node.obs-st-ok').length,
    seats: document.querySelectorAll('.obs-mesh-seat').length,
    seat_missing: (() => { const m = document.querySelector('.obs-mesh-band-seat .obs-mesh-missing'); return m && !m.hidden ? m.textContent : null; })() })`);
  await fetch(`${target.origin}/__harness/state?set=healthy`);
  await ev("document.querySelector('.obs-nav[data-view=overview]').click(); true");
  out.steps.mesh = { healthy: meshCount, arrow_moved_to: second, picked, after_poll: afterPoll, seat_pick: seatPick, unknown: meshUnknown,
    pass: meshCount.svc === meshCount.expected_svc && meshCount.seat === meshCount.expected_seat && meshCount.lines === 0
      && !meshCount.topology_shown && !!second && picked.pressed === 'true' && picked.title === second.split(':').slice(1).join(':')
      && /not measured: host, last seen, model placement, GPU and load, dependencies/.test(picked.absent)
      && afterPoll.same_focus && afterPoll.still_pressed === 'true'
      && /^seat:/.test(seatPick.key) && seatPick.kind === 'Registered seat' && seatPick.pressed === 'true'
      && meshUnknown.words.length > 0 && meshUnknown.words.every((w) => w === 'unknown') && meshUnknown.ok_tinted === 0
      && meshUnknown.seats === 0 && !!meshUnknown.seat_missing };
  await ev("localStorage.setItem('ss-view', 'overview'); true");

  // 12. The chronicle reader in the page (S5). With the explorer on:
  //     - opening Chronicle builds the reader without leaving the page: the
  //       same Terminal object, the stream open, 0 resizes, 0 starts, the
  //       address unchanged;
  //     - its list reads exactly as the /explorer page's list (same script),
  //       and every lived and protected row shows exactly the fields the API
  //       sent for it (time, layer, label, notice) and nothing else;
  //     - opening an entry fills the reading pane; when the reader is narrow
  //       (under 760 px) the pane is hidden until an entry is opened.
  //     With the explorer switched off (the harness answers 404 "not
  //     enabled", as the real server does): the reader says it is switched
  //     off and draws no row.
  const rowLeaves = (listSel) => `(() => Array.from(document.querySelectorAll('${listSel} > li')).map((li) => ({
      kind: li.className, leaves: Array.from(li.querySelectorAll('*')).filter((e) => !e.childElementCount).map((e) => e.textContent) })))()`;
  await cdp.send('Page.navigate', { url: `${target.origin}/explorer` });
  await sleep(o.wait);
  const pageList = await ev("document.getElementById('ex-list').innerText");
  const pageCoverage = await ev("document.getElementById('ex-coverage').innerText");
  await cdp.send('Page.navigate', { url: target.url });
  await sleep(o.wait);
  await ev("window.__t1 = hq.term; window.__seq1 = hq.lastSeq; window.__href1 = location.href; true");
  const r1 = resizes(); const st1 = starts();
  await ev("document.querySelector('.obs-nav[data-view=record]').click(); true");
  await sleep(1500);
  const api = await ev(`fetch('/explorer/api/list?page=1&size=50', { cache: 'no-store' }).then((r) => r.json())`, true);
  const inPage = await ev(`({ list: (document.getElementById('obs-ex-list') || {}).innerText || null,
    coverage: (document.getElementById('obs-ex-coverage') || {}).innerText || null,
    rows: document.querySelectorAll('#obs-ex-list > li.ex-row').length,
    detail_shown: !!document.getElementById('obs-ex-detail') && document.getElementById('obs-ex-detail').getClientRects().length > 0,
    reader_width: (document.querySelector('.obs-reader-body') || { clientWidth: 0 }).clientWidth })`);
  const leaves = await ev(rowLeaves('#obs-ex-list'));
  await ev("document.querySelector('#obs-ex-list .ex-first').click(); true");
  await sleep(800);
  const openedEntry = await ev(`({ shown: document.getElementById('obs-ex-detail').getClientRects().length > 0,
    text: (document.querySelector('#obs-ex-detail pre.ex-text') || {}).textContent || null })`);
  const termAfter = await ev("({ same: window.__t1 === hq.term, open: !!hq.es && hq.es.readyState === 1, seq: hq.lastSeq === window.__seq1, href: location.href === window.__href1 })");
  const resizesReader = resizes() - r1; const startsReader = starts() - st1;
  // lived and protected rows against the API's own fields
  const apiRows = (api && api.rows) || [];
  const fmt = (t) => (!t ? 'time unknown' : t.unreadable ? 'unreadable stamp' : t.unavailable ? `Stack time unavailable (${t.unavailable})` : `${t.plain} · ${t.zone}`);
  const special = [];
  apiRows.forEach((r, i) => {
    if (r.kind === 'entry') return;
    const want = [fmt(r.time), r.layer, r.label, r.notice].filter((x) => x !== undefined && x !== null && x !== '').sort();
    const got = (leaves[i] ? leaves[i].leaves : []).slice().sort();
    special.push({ kind: r.kind, want, got, same: JSON.stringify(want) === JSON.stringify(got) });
  });
  const narrow = inPage.reader_width < 760;
  await fetch(`${target.origin}/__harness/explorer?set=off`);
  await cdp.send('Page.navigate', { url: target.url });
  await sleep(o.wait);
  await ev("document.querySelector('.obs-nav[data-view=record]').click(); true");
  await sleep(1200);
  const off = await ev(`({ off_text: (document.querySelector('#obs-ex-list .ex-off') || {}).textContent || null,
    rows: document.querySelectorAll('#obs-ex-list > li.ex-row').length,
    coverage: (document.getElementById('obs-ex-coverage') || {}).textContent || null })`);
  await fetch(`${target.origin}/__harness/explorer?set=on`);
  await ev("document.querySelector('.obs-nav[data-view=overview]').click(); true");
  out.steps.reader = { page_list_equal: inPage.list === pageList, page_coverage_equal: inPage.coverage === pageCoverage,
    rows: inPage.rows, api_rows: apiRows.length, lived_and_protected: special, narrow, detail_before_open: inPage.detail_shown,
    opened: openedEntry, terminal: termAfter, resizes: resizesReader, starts: startsReader, switched_off: off,
    pass: inPage.list === pageList && inPage.coverage === pageCoverage && inPage.rows === apiRows.length
      && special.length >= 2 && special.some((x) => x.kind === 'lived') && special.some((x) => x.kind === 'protected') && special.every((x) => x.same)
      && openedEntry.shown && !!openedEntry.text && (narrow ? !inPage.detail_shown : inPage.detail_shown)
      && termAfter.same && termAfter.open && termAfter.seq && termAfter.href && resizesReader === 0 && startsReader === 0
      && /switched off/.test(off.off_text || '') && off.rows === 0 && off.coverage === 'explorer switched off' };

  // 13. Motion (S6). The run emulates the system's reduced-motion setting
  //     (shoot's default); this step turns it off, then back on at the end.
  //     a. Idle after load, per setting: Live runs only the aurora's drift
  //        (its toggle is on by default), Calm and Reduced run nothing; every
  //        running animation is opacity or transform; no .topo-edge animates.
  //     b. Cues only for measured changes, recorded by a MutationObserver the
  //        check installs (a cue class lives until the next poll redraws):
  //        none on the first polls; Live, healthy -> stale: a ring on exactly
  //        the services that changed (tunnel, watchman) and the pill;
  //        stale -> down: newly observed feed rows enter, older ones do not;
  //        Calm: word cues, no ring; Reduced: nothing.
  //     c. The system's setting wins over Live: nothing runs, nothing cues.
  //     d. A hidden tab (SIMULATED: headless pages are never hidden, so
  //        document.hidden is overridden and visibilitychange dispatched; the
  //        console stops polling and on return polls once): nothing runs
  //        while hidden (the aurora's drift is paused), and a change made
  //        while hidden is not replayed.
  //     e. A layout switch round trip replays nothing.
  //     f. The feed's row count is the same across polls of an unchanged
  //        snapshot (no duplicate activity on refresh).
  await cdp.send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-reduced-motion', value: 'no-preference' }] });
  const ALLOWED_PROPS = new Set(['opacity', 'transform']);
  const runningAnims = `document.getAnimations().filter((a) => a.playState === 'running').map((a) => {
      const t = a.effect && a.effect.target;
      const cls = t ? String(t.className && t.className.baseVal !== undefined ? t.className.baseVal : t.className || '') : '';
      const props = a.effect && a.effect.getKeyframes ? Array.from(new Set(a.effect.getKeyframes().flatMap((k) => Object.keys(k))))
        .filter((x) => !['offset', 'easing', 'composite', 'computedOffset'].includes(x)) : [];
      return { name: a.animationName || a.transitionProperty || '?', target: t ? (t.id ? '#' + t.id : cls.split(' ')[0]) + (a.effect.pseudoElement || '') : null, props };
    })`;
  const watchCues = `(() => { window.__cues = []; if (window.__cueObs) window.__cueObs.disconnect();
      // One batch of records can show one class arriving several times (the
      // redraw's className, the cue's remove and add); count it once per
      // element per batch.
      window.__cueObs = new MutationObserver((ms) => { const seen = new Set(); for (const m of ms) { const t = m.target; if (!t.classList) continue;
        const before = (m.oldValue || '').split(' ');
        for (const c of ['obs-cue-ring', 'obs-cue-word', 'obs-enter']) {
          const k = c + ' ' + (t.dataset.key || (t.dataset.ts ? 'ts:' + t.dataset.ts : '') || t.id || '');
          if (t.classList.contains(c) && !before.includes(c) && !seen.has(k)) { seen.add(k); window.__cues.push(k); }
        } } });
      window.__cueObs.observe(document.body, { subtree: true, attributes: true, attributeFilter: ['class'], attributeOldValue: true });
      return true; })()`;
  const mode = async (m) => {
    await fetch(`${target.origin}/__harness/state?set=healthy`);
    await ev(`localStorage.setItem('ss-motion', '${m}'); true`);
    await cdp.send('Page.navigate', { url: target.url });
    await sleep(o.wait);
    await ev(watchCues);
    await sleep(3500);  // past one more poll of the unchanged snapshot
  };
  const switchTo = async (st) => { await fetch(`${target.origin}/__harness/state?set=${st}`); await sleep(4200); return ev('window.__cues.splice(0)'); };
  const idle = {};
  const cues = {};
  for (const m of ['live', 'calm', 'reduced']) {
    await mode(m);
    idle[m] = { motion: await ev('document.documentElement.dataset.motion'), running: await ev(runningAnims),
      edges_animated: await ev("Array.from(document.querySelectorAll('.topo-edge')).filter((e) => getComputedStyle(e).animationName !== 'none').length"),
      cues_on_first_polls: await ev('window.__cues.splice(0)') };
    cues[m] = { to_stale: await switchTo('stale') };
    if (m === 'live') {
      const rows0 = await ev("Array.from(document.querySelectorAll('#feed > .feed-row')).map((r) => Number(r.dataset.ts))");
      const base = Math.max(...rows0);
      cues[m].to_down = await switchTo('down');
      cues[m].baseline_newest_ts = base;
      const rows1 = await ev("document.querySelectorAll('#feed > .feed-row').length");
      await sleep(3500);
      const rows2 = await ev("document.querySelectorAll('#feed > .feed-row').length");
      cues[m].feed_rows_two_polls = [rows1, rows2];
    }
  }
  // c. the system's setting wins
  await cdp.send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-reduced-motion', value: 'reduce' }] });
  await mode('live');
  const osWins = { motion: await ev('document.documentElement.dataset.motion'), running: await ev(runningAnims),
    note_shown: await ev("!document.getElementById('obs-motion-note').hidden"), to_stale: await switchTo('stale') };
  await cdp.send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-reduced-motion', value: 'no-preference' }] });
  // d. hidden tab, simulated
  await mode('live');
  await ev(`(() => { Object.defineProperty(document, 'hidden', { configurable: true, get: () => true });
      Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => 'hidden' });
      document.dispatchEvent(new Event('visibilitychange')); return true; })()`);
  await fetch(`${target.origin}/__harness/state?set=stale`);
  await sleep(4000);
  const whileHidden = await ev(`({ tab_hidden: document.documentElement.getAttribute('data-tab-hidden'), cues: window.__cues.splice(0),
    running: document.getAnimations().filter((a) => a.playState === 'running').length })`);
  await ev(`(() => { Object.defineProperty(document, 'hidden', { configurable: true, get: () => false });
      Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => 'visible' });
      document.dispatchEvent(new Event('visibilitychange')); return true; })()`);
  await sleep(4500);
  const afterReturn = await ev("window.__cues.splice(0)");
  // e. layout round trip
  await mode('live');
  await ev("document.querySelector('.obs-rail-switch').click(); true");
  await sleep(500);
  await fetch(`${target.origin}/__harness/state?set=stale`);
  await sleep(4000);
  await ev("document.getElementById('layout-switch').click(); true");
  await sleep(4500);
  const afterLayout = await ev("window.__cues.splice(0)");
  await fetch(`${target.origin}/__harness/state?set=healthy`);
  await ev("localStorage.removeItem('ss-motion'); true");
  if (o.motion === 'reduced') {
    await cdp.send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-reduced-motion', value: 'reduce' }] });
  }
  const keysOf = (list, cls) => list.filter((x) => x.startsWith(cls + ' ')).map((x) => x.slice(cls.length + 1)).sort();
  const liveStale = cues.live.to_stale;
  const liveDown = cues.live.to_down;
  const entered = keysOf(liveDown, 'obs-enter').map((x) => Number(x.replace('ts:', '')));
  const propsOk = Object.values(idle).every((x) => x.running.every((a) => a.props.every((p) => ALLOWED_PROPS.has(p))));
  out.steps.motion = { idle, cues, os_reduced_wins: osWins, hidden_tab_simulated: { while_hidden: whileHidden, after_return: afterReturn },
    after_layout_round_trip: afterLayout, entered_ts: entered,
    pass: propsOk
      && idle.live.motion === 'live' && idle.live.running.every((a) => /^bg-aurora/.test(a.target || '')) && idle.live.running.length > 0
      && idle.calm.running.length === 0 && idle.reduced.running.length === 0
      && Object.values(idle).every((x) => x.edges_animated === 0 && x.cues_on_first_polls.length === 0)
      && JSON.stringify(keysOf(liveStale, 'obs-cue-ring')) === JSON.stringify(['status-pill', 'svc:tunnel', 'svc:watchman'])
      && entered.length > 0 && entered.every((t) => t > cues.live.baseline_newest_ts)
      && cues.live.feed_rows_two_polls[0] === cues.live.feed_rows_two_polls[1]
      && keysOf(cues.calm.to_stale, 'obs-cue-ring').length === 0 && keysOf(cues.calm.to_stale, 'obs-cue-word').length === 3
      && cues.reduced.to_stale.length === 0
      && osWins.motion === 'reduced' && osWins.running.length === 0 && osWins.note_shown && osWins.to_stale.length === 0
      && whileHidden.tab_hidden === '1' && whileHidden.cues.length === 0 && whileHidden.running === 0 && afterReturn.length === 0
      && afterLayout.length === 0 };

  // 14. No old green and no calm word beside UNREACHABLE, on EVERY view
  //     (review round 1, F2). For each view: a healthy load,
  //     that view chosen, then the console stops answering; after the next
  //     poll the header says UNREACHABLE and, in everything drawn (the header,
  //     the incident strip, the right rail and the view's own area):
  //       a. no element is in the observatory's mint (colour, fill, stroke or
  //          background): a last-known panel is neutral, so nothing is exempt
  //          but the terminal's own output (#hq-term: the session's text and
  //          xterm's colours, not a reading of the console);
  //       b. no element with an ok/up class, and no leaf whose own words are a
  //          calm word, outside a panel marked last known (left out of the
  //          words, as not a reading: a control's own label, and the chronicle
  //          reader, which reads the explorer's routes, not the snapshot);
  //       c. every drawn panel that still holds the last good poll's reading
  //          carries the drawn line saying it is the last known reading (the
  //          panels redrawn on a failure are named and left out: the HQ panel,
  //          WHAT IS RUNNING, the governance summary, the Mesh card and the
  //          chronicle reader);
  //       d. the header's "N/M UP" count is not drawn;
  //     and the same after a layout round trip (observatory -> classic ->
  //     observatory) made inside one evaluation, so no poll can come between
  //     (a switch back once redrew the old snapshot as current). No /hq/start
  //     is sent, and the marking does not move the terminal: the HQ panel's
  //     outer height is unchanged, nothing inside it is marked last known, and
  //     the terminal host's height changes by exactly minus the change of the
  //     HQ panel's own head. That last clause is needed because app.js itself
  //     (both layouts, before V3) rewrites the panel's note on a failed poll
  //     ("console unreachable"), and where the long healthy note wraps (1024
  //     wide) the head shrinks and the terminal grows, which posts a fitted
  //     /hq/resize on the failure and again on recovery (measured, builder 4,
  //     2026-12-09; classic does the same). Those resizes are counted and
  //     reported, not part of the pass.
  //     The positive control: on the healthy load before, the same scan finds
  //     green on the page.
  const SCAN_GREEN = `(() => {
    const probe = document.createElement('span'); probe.style.color = 'var(--up)'; document.body.appendChild(probe);
    const up = getComputedStyle(probe).color; probe.remove();
    const v = document.documentElement.dataset.view;
    const roots = ['.topbar', '#incident-strip', '#obs-right', v === 'overview' ? '.col-center' : '.obs-view[data-view="' + v + '"]'];
    const calm = /\\b(quiet|ok|clear|healthy|operational|agree)\\b/i;
    const SKIP = '#hq-panel, .panel-hq, .panel-running, .obs-gov-summary, .obs-mesh, .obs-reader';
    const name = (e, cls) => (e.id ? '#' + e.id : e.tagName.toLowerCase() + '.' + cls.split(' ')[0]);
    const green = [], classed = [], calmWords = [], unmarked = [];
    for (const sel of roots) {
      for (const root of document.querySelectorAll(sel)) {
        for (const e of [root, ...root.querySelectorAll('*')]) {
          if (!e.getClientRects().length || e.closest('#hq-term')) continue;
          const cs = getComputedStyle(e);
          if (cs.visibility === 'hidden') continue;
          const cls = String(e.className && e.className.baseVal !== undefined ? e.className.baseVal : e.className || '');
          const lastKnown = !!e.closest('.obs-last-known');
          if ([cs.color, cs.fill, cs.stroke, cs.backgroundColor].includes(up)
              && (e.childElementCount === 0 || e.namespaceURI === 'http://www.w3.org/2000/svg')) green.push(name(e, cls));
          if (/(^|\\s)(is-ok|is-up|obs-st-ok)(\\s|$)/.test(cls) && !lastKnown) classed.push(name(e, cls));
          const own = Array.from(e.childNodes).filter((n) => n.nodeType === 3).map((n) => n.textContent).join(' ').trim();
          // Not a reading: a control's own verb ("Clear" on the reader's filter)
          // and the chronicle reader, which reads the explorer's own routes.
          const notReading = !!e.closest('button, input, select, .obs-reader');
          if (own && calm.test(own) && !lastKnown && !notReading) calmWords.push(name(e, cls) + ' [' + own.slice(0, 40) + ']');
        }
        for (const sec of root.querySelectorAll('section.panel')) {
          if (!sec.getClientRects().length || sec.matches(SKIP)) continue;
          const line = sec.querySelector(':scope > .obs-last-known-line');
          if (!line || !line.getClientRects().length || !/last known/.test(line.textContent)) unmarked.push(sec.getAttribute('aria-labelledby'));
        }
      }
    }
    const upText = document.getElementById('status-uptext');
    return { label: (document.getElementById('status-label') || {}).textContent || null, view: v, green: green.slice(0, 12), green_count: green.length,
      classed: classed.slice(0, 8), calm: calmWords.slice(0, 8), unmarked,
      uptext_drawn: !!upText && upText.getClientRects().length > 0 ? upText.textContent : null };
  })()`;
  const clean = (x) => /UNREACHABLE/.test(x.label || '') && x.green_count === 0 && x.classed.length === 0
    && x.calm.length === 0 && x.unmarked.length === 0 && x.uptext_drawn === null;
  const HQ_BOX = `(() => { const p = document.getElementById('hq-panel');
    const hd = p && p.querySelector(':scope > .panel-head'); const t = document.getElementById('hq-term');
    return { panel: p ? Math.round(p.getBoundingClientRect().height) : null, head: hd ? Math.round(hd.getBoundingClientRect().height) : null,
      host: t ? t.clientHeight : null,
      marked_inside: !!p && (p.classList.contains('obs-last-known') || !!p.querySelector('.obs-last-known, .obs-last-known-line')) }; })()`;
  const terminalKept = (b, a) => !a.marked_inside && Math.abs(a.panel - b.panel) <= 1
    && Math.abs((a.host - b.host) + (a.head - b.head)) <= 1;
  const perView = {};
  let classicSame = null;
  for (const v of ['overview', 'mesh', 'governance', 'record', 'system']) {
    await fetch(`${target.origin}/__harness/state?set=healthy`);
    await ev(`localStorage.setItem('ss-view', '${v}'); true`);
    await cdp.send('Page.navigate', { url: target.url });
    await sleep(o.wait);
    const before = await ev(SCAN_GREEN);
    const hq0 = await ev(HQ_BOX);
    const r1 = resizes(); const s1 = starts();
    await fetch(`${target.origin}/__harness/state?set=unreachable`);
    await sleep(4500);
    const after = await ev(SCAN_GREEN);
    const hq1 = await ev(HQ_BOX);
    const roundTrip = await ev(`(() => { window.consoleLayout.set('classic'); window.consoleLayout.set('observatory'); return ${SCAN_GREEN}; })()`);
    await sleep(600);
    const hq2 = await ev(HQ_BOX);
    if (v === 'system') {
      // For information only, not part of the pass: the classic layout at the
      // same moment (the switch in place, no reload, no poll between).
      classicSame = await ev(`(() => { window.consoleLayout.set('classic'); const n = document.querySelectorAll('#topology .is-ok, #topology .is-up').length;
        window.consoleLayout.set('observatory'); return { classic_topology_ok_elements: n }; })()`);
    }
    perView[v] = { green_before: before.green_count, after, after_layout_round_trip: roundTrip,
      hq_panel: { healthy: hq0, after: hq1, after_round_trip: hq2 },
      resizes_for_information: resizes() - r1, starts: starts() - s1,
      pass: before.green_count > 0 && clean(after) && clean(roundTrip) && terminalKept(hq0, hq1) && terminalKept(hq0, hq2)
        && starts() - s1 === 0 };
  }
  await fetch(`${target.origin}/__harness/state?set=healthy`);
  await ev("localStorage.setItem('ss-view', 'overview'); true");
  out.steps.unreachable_after_healthy = { views: perView, classic_same_moment_for_information: classicSame,
    pass: Object.values(perView).every((x) => x.pass) };

  // 15. Red only for a confirmed fault (review round 1, F3). On every state
  //     that draws one (unknown, empty, stale, down) and every view: no drawn
  //     text in the fault red whose own words are an absent, unknown, partial
  //     or unavailable reading. And each such line the review named is drawn,
  //     neutral (muted), where the made-up data (the real server's statuses
  //     only) puts it, with the fault path kept red where the server reports
  //     a fault:
  //       empty/Chronicle  "CATALOG ABSENT" (open_threads_index "absent"): muted
  //       empty/System     expected listeners "absent": muted
  //       down/System      expected listeners "malformed:...": RED (positive control)
  //       down/Chronicle   the spiral's "insights/handoffs unavailable": muted
  //       healthy/System   expected listeners "found": no such line at all
  //       healthy/Mesh     every seat's "enabled" muted, as the Mesh card's word
  //       healthy/Chronicle the reader's "partial read" (first entry): muted
  //       stale (open honk signals, no open halt): the urgent number gold, not red
  //       down (an open halt): the urgent number red
  //       healthy/Chronicle the self-model's BLIND SPOT: gold, word and border (F6)
  const COLOURS = `(() => { const p = document.createElement('span'); document.body.appendChild(p);
    const c = (v) => { p.style.color = v; return getComputedStyle(p).color; };
    const out = { red: c('var(--down)'), muted: c('var(--muted)'), gold: c('var(--gold)'), mint: c('var(--up)') }; p.remove(); return out; })()`;
  const RED_WORDS = `(() => { const p = document.createElement('span'); p.style.color = 'var(--down)'; document.body.appendChild(p);
    const red = getComputedStyle(p).color; p.remove();
    // The words of an absent, unknown, partial or unavailable reading. The
    // expected-listeners note's own lead-in ("no expected list found") is not
    // among them: it also heads the malformed and unreadable lines, which are
    // a fault; its status in brackets says which.
    const words = /\\b(absent|unavailable|unknown|unmeasured|not measured|partial|no data|not read|not_supplied)\\b/i;
    const hits = [];
    for (const e of document.querySelectorAll('body *')) {
      if (!e.getClientRects().length || e.closest('#hq-term')) continue;
      const own = Array.from(e.childNodes).filter((n) => n.nodeType === 3).map((n) => n.textContent).join(' ').trim();
      if (own && words.test(own) && getComputedStyle(e).color === red) hits.push((e.className || e.tagName) + ' [' + own.slice(0, 60) + ']');
    }
    return hits; })()`;
  const look = (sel) => `(() => { const all = Array.from(document.querySelectorAll(${JSON.stringify(sel)})).filter((e) => e.getClientRects().length);
    return all.map((e) => ({ text: e.textContent.trim().slice(0, 80), color: getComputedStyle(e).color })); })()`;
  const visit = async (st, v) => {
    await fetch(`${target.origin}/__harness/state?set=${st}`);
    await ev(`localStorage.setItem('ss-view', '${v}'); true`);
    await cdp.send('Page.navigate', { url: target.url });
    await sleep(o.wait);
  };
  const col = await ev(COLOURS);
  const redWords = {};
  for (const st of ['unknown', 'empty', 'stale', 'down']) {
    for (const v of ['overview', 'mesh', 'governance', 'record', 'system']) {
      await visit(st, v);
      const hits = await ev(RED_WORDS);
      if (hits.length) redWords[`${st}/${v}`] = hits;
    }
  }
  const named = {};
  await visit('empty', 'record'); named.catalog_absent = await ev(look('.oti-absent-title'));
  await visit('empty', 'system'); named.listeners_absent = await ev(look('.panel-guardian .spi-foot.is-missing'));
  await visit('down', 'system'); named.listeners_malformed = await ev(look('.panel-guardian .spi-foot.is-missing'));
  named.urgent_down = await ev(look('#obs-urgent b'));
  await visit('down', 'record'); named.spiral_unavailable = await ev(look('.panel-spiral .spi-foot.is-missing'));
  await visit('healthy', 'system'); named.listeners_found = await ev(look('.panel-guardian .spi-foot.is-missing'));
  await visit('healthy', 'mesh');
  named.seat_state = await ev(look('.seat-state'));
  named.mesh_seat_word = await ev(look('.obs-mesh-seat .obs-mesh-word'));
  await visit('healthy', 'record');
  await sleep(800);
  await ev("(() => { const b = document.querySelector('#obs-ex-list .ex-first'); if (b) b.click(); return true; })()");
  await sleep(1000);
  named.partial_read = await ev(look('.obs-reader .ex-partial'));
  named.blind_spot = await ev(`(() => Array.from(document.querySelectorAll('.mir-entry.m-blind_spot')).filter((e) => e.getClientRects().length)
    .map((e) => ({ text: (e.querySelector('.mir-cat') || {}).textContent || '', color: getComputedStyle(e.querySelector('.mir-cat')).color,
      border: getComputedStyle(e).borderLeftColor })))()`);
  await visit('stale', 'overview'); named.urgent_stale = await ev(look('#obs-urgent b'));
  await fetch(`${target.origin}/__harness/state?set=healthy`);
  await ev("localStorage.setItem('ss-view', 'overview'); true");
  const one = (x, re, colour) => x.length >= 1 && x.every((e) => re.test(e.text) && e.color === colour);
  const checks = {
    no_red_unknown_words: Object.keys(redWords).length === 0,
    catalog_absent_muted: one(named.catalog_absent, /^CATALOG ABSENT$/, col.muted),
    listeners_absent_muted: one(named.listeners_absent, /\(absent\)/, col.muted),
    listeners_malformed_red: one(named.listeners_malformed, /\(malformed:/, col.red),
    spiral_unavailable_muted: one(named.spiral_unavailable, /unavailable/, col.muted),
    listeners_found_no_line: named.listeners_found.length === 0,
    seats_muted_one_voice: one(named.seat_state, /^(enabled|not enabled|disabled)$/, col.muted) && one(named.mesh_seat_word, /^(enabled|disabled|not stated)$/, col.muted),
    partial_read_muted: one(named.partial_read, /^partial read: /, col.muted),
    urgent_honk_only_gold: one(named.urgent_stale, /^\d+$/, col.gold),
    urgent_halt_red: one(named.urgent_down, /^\d+$/, col.red),
    blind_spot_gold: one(named.blind_spot, /^BLIND SPOT$/, col.gold) && named.blind_spot.every((e) => e.border === col.gold),
  };
  out.steps.red_only_for_a_confirmed_fault = { colours: col, red_unknown_words: redWords, named, checks,
    pass: Object.values(checks).every(Boolean) };

  out.pass = Object.values(out.steps).every((x) => x.pass);
  console.log(`tour ${o.tour}: ${Object.entries(out.steps).map(([k, x]) => `${k}=${x.pass ? 'pass' : 'FAIL'}`).join(' ')}`);
  return out;
}

// --contrast 1: a rendered contrast audit of every view shot. For every
// visible element that holds text of its own, its computed colour against its
// composited background: the background colours of the element and its
// ancestors, alpha-blended from the page up (overlapping non-ancestors and
// the faint aurora are not counted). Small text needs 4.5:1, large text
// (24 px, or 18.66 px bold) 3:1 (WCAG AA). Left out, and named: the HQ
// terminal (#hq-term: xterm's own theme on the DEMO stream) and disabled
// controls (WCAG exempts inactive components).
const CONTRAST_AUDIT = `(() => {
  const parse = (c) => { const m = c.match(/rgba?\\(([^)]+)\\)/); if (!m) return null;
    const p = m[1].split(/[ ,\\/]+/).filter(Boolean).map(Number); return [p[0], p[1], p[2], p.length > 3 ? p[3] : 1]; };
  const over = (top, bot) => { const a = top[3]; return [0, 1, 2].map((i) => top[i] * a + bot[i] * (1 - a)).concat(1); };
  const lum = (c) => { const f = (v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); };
    return 0.2126 * f(c[0]) + 0.7152 * f(c[1]) + 0.0722 * f(c[2]); };
  const ratio = (a, b) => { const x = lum(a), y = lum(b); return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05); };
  const bgOf = (el) => { const chain = []; for (let n = el; n && n.nodeType === 1; n = n.parentElement) chain.push(n);
    let acc = [255, 255, 255, 1]; for (const n of chain.reverse()) { const c = parse(getComputedStyle(n).backgroundColor); if (c && c[3] > 0) acc = over(c, acc); } return acc; };
  const out = []; let checked = 0;
  for (const el of document.querySelectorAll('body *')) {
    if (el.closest('#hq-term, script, style, svg')) continue;
    if (el.closest(':disabled')) continue;
    const own = Array.from(el.childNodes).some((n) => n.nodeType === 3 && n.textContent.trim());
    if (!own || !el.getClientRects().length) continue;
    const cs = getComputedStyle(el);
    if (cs.visibility !== 'visible' || cs.display === 'none') continue;
    let op = 1; for (let n = el; n && n.nodeType === 1; n = n.parentElement) op *= Number(getComputedStyle(n).opacity);
    if (op === 0) continue;
    const fg0 = parse(cs.color); if (!fg0) continue;
    const bg = bgOf(el);
    const fg = over([fg0[0], fg0[1], fg0[2], fg0[3] * op], bg);
    const size = parseFloat(cs.fontSize), bold = Number(cs.fontWeight) >= 700;
    const need = size >= 24 || (size >= 18.66 && bold) ? 3 : 4.5;
    const r = ratio(fg, bg); checked++;
    if (r < need) out.push({ el: (el.id ? '#' + el.id : el.tagName.toLowerCase() + '.' + String(el.className).split(' ')[0]),
      text: el.textContent.trim().slice(0, 40), ratio: Math.round(r * 100) / 100, need, size,
      fg: fg.slice(0, 3).map(Math.round).join(','), bg: bg.slice(0, 3).map(Math.round).join(',') });
  }
  return { checked, fails: out };
})()`;

// --narrow 1 (S7): at widths of 900 and under, in the observatory, after each
// shot and each --views shot:
//   * first_screen: the connection pill, Stack time, the urgent count and the
//     bottom tab bar each lie wholly inside the first screen (the viewport at
//     scroll 0), are drawn, and are not covered (the element at the centre of
//     each is it or inside it);
//   * targets: every visible control (button, a[href], input, select,
//     textarea, [role=button], [tabindex] >= 0) that a finger can reach
//     (inside the document, not inside the hidden HQ panel), with its box;
//     the tab bar's own buttons are listed apart;
//   * cut: elements past the left or right edge, and elements whose own text
//     is cut off sideways by an overflow without an ellipsis (an ellipsis is a
//     deliberate, visible cut);
//   * terminal: the HQ panel is not drawn, the terminal host has no box, and
//     the HQ status line shows exactly the header's two lines;
//   * end_clear: scrolled to the bottom, the page's last content (the footer)
//     ends above the tab bar, so nothing is left behind it.
const NARROW_AUDIT = `(() => {
  const W = document.documentElement.clientWidth, H = window.innerHeight;
  const name = (n) => n.id ? '#' + n.id : n.tagName.toLowerCase() + '.' + String(n.className && n.className.baseVal !== undefined ? n.className.baseVal : n.className).split(' ')[0];
  const drawn = (n) => !!n && n.getClientRects().length > 0 && getComputedStyle(n).visibility !== 'hidden';
  window.scrollTo(0, 0);
  const first = {};
  for (const id of ['status-pill', 'clock-time', 'obs-urgent', 'obs-tabbar']) {
    const n = document.getElementById(id);
    if (!drawn(n)) { first[id] = { drawn: false, pass: false }; continue; }
    const r = n.getBoundingClientRect();
    const inside = r.top >= -0.5 && r.left >= -0.5 && r.bottom <= H + 0.5 && r.right <= W + 0.5;
    const at = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
    const uncovered = !!at && (at === n || n.contains(at));
    first[id] = { box: [r.left, r.top, r.width, r.height].map(Math.round), inside, uncovered, pass: inside && uncovered };
  }
  const sel = 'button, a[href], input, select, textarea, [role=button], [tabindex]';
  const targets = []; const tabs = [];
  for (const n of document.querySelectorAll(sel)) {
    if (!drawn(n) || n.closest('#hq-panel')) continue;
    if (n.hasAttribute('tabindex') && Number(n.getAttribute('tabindex')) < 0 && !n.matches('button, a[href], input, select, textarea')) continue;
    if (n.disabled) continue;
    const r = n.getBoundingClientRect();
    if (!r.width || !r.height) continue;
    const row = { el: name(n), text: (n.innerText || n.value || n.getAttribute('aria-label') || '').trim().slice(0, 30), w: Math.round(r.width * 10) / 10, h: Math.round(r.height * 10) / 10 };
    (n.closest('#obs-tabbar') ? tabs : targets).push(row);
  }
  const cut = [];
  for (const n of document.querySelectorAll('body *')) {
    if (!drawn(n) || n.closest('#hq-term, script, style')) continue;
    const r = n.getBoundingClientRect();
    if (!r.width || !r.height) continue;
    if (r.right > W + 1 || r.left < -1) { cut.push(name(n) + ' edge l=' + Math.round(r.left) + ' r=' + Math.round(r.right)); continue; }
    const own = Array.from(n.childNodes).some((c) => c.nodeType === 3 && c.textContent.trim());
    if (!own) continue;
    const cs = getComputedStyle(n);
    if (cs.overflowX !== 'visible' && cs.textOverflow !== 'ellipsis' && n.scrollWidth > n.clientWidth + 1) cut.push(name(n) + ' text ' + n.scrollWidth + '>' + n.clientWidth);
  }
  const panel = document.getElementById('hq-panel'), host = document.getElementById('hq-term');
  const lm = document.getElementById('obs-hq-line-main'), ls = document.getElementById('obs-hq-line-sub');
  const hm = document.getElementById('stat-hq-main'), hs = document.getElementById('stat-hq-sub');
  const terminal = { panel_display: panel ? getComputedStyle(panel).display : null,
    host_box: host ? host.clientWidth + 'x' + host.clientHeight : null,
    view: document.documentElement.dataset.view,
    line_drawn: drawn(document.getElementById('obs-hq-line')),
    line_main: lm ? lm.textContent : null, line_sub: ls ? ls.textContent : null,
    header_main: hm ? hm.textContent : null, header_sub: hs ? hs.textContent : null };
  terminal.pass = terminal.panel_display === 'none' && terminal.host_box === '0x0'
    && (terminal.view !== 'overview' || terminal.line_drawn)
    && terminal.line_main === terminal.header_main && terminal.line_sub === terminal.header_sub;
  window.scrollTo(0, document.documentElement.scrollHeight);
  const bar = document.getElementById('obs-tabbar'), foot = document.querySelector('.footer');
  const barTop = bar ? bar.getBoundingClientRect().top : null, footBottom = foot ? foot.getBoundingClientRect().bottom : null;
  window.scrollTo(0, 0);
  const tabMin = tabs.length ? Math.min(...tabs.map((t) => Math.min(t.w, t.h))) : 0;
  const small = targets.filter((t) => t.w < 44 || t.h < 44);
  const endClear = { bar_top: barTop, footer_bottom: footBottom, pass: barTop !== null && footBottom !== null && footBottom <= barTop + 0.5 };
  return { first_screen: first, tabs, tab_min: tabMin, targets_checked: targets.length, targets_under_44: small, cut: cut.slice(0, 20), cut_count: cut.length,
    terminal, end_clear: endClear,
    pass: Object.values(first).every((x) => x.pass) && tabs.length === 5 && tabMin >= 44 && small.length === 0 && cut.length === 0 && terminal.pass && endClear.pass };
})()`;

// ── The narrow tour (Console V3 S7 checks) ─────────────────────────────────
// One page, window focus emulated (as runTour), healthy state:
//   1. at 1440x900 the positive control: one A+ click sends exactly one
//      /hq/resize (A- puts the size back, one more);
//   2. the same page narrowed to --narrow-tour (no reload): the HQ panel is
//      not drawn, the terminal host has no box, and no /hq/resize is sent;
//   3. a tour of every view by the bottom tab bar: zero /hq/resize, zero
//      /hq/start, aria-current follows, the Workroom column shows only on
//      Overview (with the HQ status line in it);
//   4. the keyboard on the bar: ArrowRight moves focus to the next tab with a
//      visible outline, Enter chooses it, a single letter changes nothing;
//   5. Ctrl+Shift+F at this width: focus mode is left at once (the terminal is
//      not drawn here, so there is nothing to fill the screen with), the page
//      is not left blank (the HQ status line and ACTIVITY are drawn), and no
//      /hq/resize is sent;
//   6. the same Terminal object, the stream open, the sequence unchanged;
//   7. widened back to 1440x900: the panel and the terminal return at their
//      size; resizes there are counted, not forbidden;
//   8. a fresh load AT the narrow width sends no /hq/resize and no /hq/start
//      (a phone-sized viewer never resizes the shared terminal);
//   9. a fresh wide load that reopens on another view (Workroom hidden) sends
//      no /hq/resize;
//  10. with HQ NOT running, the launcher's /?start=hq at this width sends no
//      /hq/start and the page says HQ was not started here; at 1440x900 the
//      same attempt sends exactly one, at a fitted size (review round 1, F1);
//  11. with HQ running, terminal queries fed down the stream get no answer
//      (no /hq/input) from this never-fitted terminal; at 1440 they do, and a
//      terminal fitted at 1440 then hidden by a view still answers (F5).
async function runNarrowTour(cdp, o, target, report) {
  const [w, h] = o['narrow-tour'].split('x').map(Number);
  if (!w || !h || w > 900) fail('--narrow-tour must be WIDTHxHEIGHT with a width of 900 or under');
  const ev = async (expression) => (await cdp.send('Runtime.evaluate', { expression, returnByValue: true })).result.value;
  const resizes = () => report.posts.filter((x) => x === 'POST /hq/resize').length;
  const starts = () => report.posts.filter((x) => x === 'POST /hq/start').length;
  const key = async (k, code, vk, modifiers = 0, text) => {
    await cdp.send('Input.dispatchKeyEvent', { type: 'keyDown', key: k, code, windowsVirtualKeyCode: vk, modifiers, text });
    await cdp.send('Input.dispatchKeyEvent', { type: 'keyUp', key: k, code, windowsVirtualKeyCode: vk, modifiers });
  };
  const wide = { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false };
  const narrow = { width: w, height: h, deviceScaleFactor: 1, mobile: true };
  const out = { size: o['narrow-tour'], steps: {} };
  await cdp.send('Emulation.setDeviceMetricsOverride', wide);
  await cdp.send('Emulation.setFocusEmulationEnabled', { enabled: true });
  await fetch(`${target.origin}/__harness/state?set=healthy`);
  await ev("localStorage.setItem('ss-view', 'overview'); true");
  await cdp.send('Page.navigate', { url: target.url });
  await sleep(o.wait);
  out.layout = await ev('document.documentElement.dataset.layout');
  if (out.layout !== 'observatory') fail(`the narrow tour is an observatory check, but its page loaded in layout ${out.layout}; give --path '/?layout=observatory'`);
  await ev('window.__t0 = hq.term; window.__seq0 = hq.lastSeq; true');
  const box = `({ panel: getComputedStyle(document.getElementById('hq-panel')).display,
    host: document.getElementById('hq-term').clientWidth + 'x' + document.getElementById('hq-term').clientHeight,
    view: document.documentElement.dataset.view })`;

  let r0 = resizes();
  await ev("document.getElementById('hq-font-up').click(); true");
  await sleep(900);
  const control = resizes() - r0;
  await ev("document.getElementById('hq-font-down').click(); true");
  await sleep(900);
  const wideBox = await ev(box);
  out.steps.positive_control = { resizes_after_one_font_click: control, wide: wideBox, pass: control === 1 && wideBox.panel !== 'none' };

  await sleep(600);
  r0 = resizes();
  await cdp.send('Emulation.setDeviceMetricsOverride', narrow);
  await sleep(1500);
  const narrowed = await ev(box);
  out.steps.narrowed = { ...narrowed, resizes: resizes() - r0,
    pass: narrowed.panel === 'none' && narrowed.host === '0x0' && resizes() - r0 === 0 };

  r0 = resizes();
  const s0 = starts();
  const seen = [];
  const order = ['mesh', 'governance', 'record', 'system', 'overview'];
  for (const v of order) {
    await ev(`document.querySelector('.obs-tab[data-view=${v}]').click(); true`);
    await sleep(700);
    seen.push(await ev(`({ view: document.documentElement.dataset.view,
      current: (document.querySelector('.obs-tab[aria-current=page]') || {}).dataset.view || null,
      workroom: getComputedStyle(document.querySelector('.col-center')).display,
      hq_line: document.getElementById('obs-hq-line').getClientRects().length > 0 })`));
  }
  out.steps.tab_tour = { views: seen, resizes: resizes() - r0, starts: starts() - s0,
    pass: resizes() - r0 === 0 && starts() - s0 === 0
      && seen.every((x, i) => x.view === order[i] && x.current === order[i])
      && seen.slice(0, 4).every((x) => x.workroom === 'none') && seen[4].workroom !== 'none' && seen[4].hq_line };

  await ev("document.querySelector('.obs-tab[aria-current=page]').focus(); true");
  await key('ArrowRight', 'ArrowRight', 39);
  const afterArrow = await ev('document.activeElement && document.activeElement.dataset.view');
  const outline = await ev('getComputedStyle(document.activeElement).outlineStyle');
  await key('Enter', 'Enter', 13, 0, '\r');
  await sleep(300);
  const afterEnter = await ev('document.documentElement.dataset.view');
  await ev('document.activeElement.blur(); document.body.focus(); true');
  await key('m', 'KeyM', 77, 0, 'm');
  await sleep(300);
  const afterLetter = await ev('document.documentElement.dataset.view');
  out.steps.keyboard = { after_arrow_focus: afterArrow, focus_outline: outline, after_enter_view: afterEnter, after_letter_m_view: afterLetter,
    pass: afterArrow === 'mesh' && outline !== 'none' && afterEnter === 'mesh' && afterLetter === 'mesh' };

  await ev("document.querySelector('.obs-tab[data-view=overview]').click(); true");
  await sleep(400);
  r0 = resizes();
  await key('F', 'KeyF', 70, 2 | 8);
  await sleep(800);
  const afterKey = await ev(`({ focus: document.body.classList.contains('hq-focus'), view: document.documentElement.dataset.view,
    hq_line: document.getElementById('obs-hq-line').getClientRects().length > 0,
    activity: document.querySelector('.panel-act').getClientRects().length > 0,
    tabbar: document.getElementById('obs-tabbar').getClientRects().length > 0 })`);
  out.steps.focus_key_at_narrow = { ...afterKey, resizes: resizes() - r0,
    pass: !afterKey.focus && afterKey.hq_line && afterKey.activity && afterKey.tabbar && resizes() - r0 === 0 };

  const term = await ev('({ same: window.__t0 === hq.term, open: !!hq.es && hq.es.readyState === 1, seq: hq.lastSeq === window.__seq0 })');
  out.steps.terminal_untouched = { ...term, pass: term.same && term.open && term.seq };

  r0 = resizes();
  await cdp.send('Emulation.setDeviceMetricsOverride', wide);
  await sleep(1500);
  const widened = await ev(box);
  out.steps.widened_back = { ...widened, resizes_counted: resizes() - r0,
    pass: widened.panel !== 'none' && widened.host === wideBox.host };

  await cdp.send('Emulation.setDeviceMetricsOverride', narrow);
  r0 = resizes();
  const s1 = starts();
  await cdp.send('Page.navigate', { url: target.url });
  await sleep(o.wait);
  await ev("document.getElementById('hq-font-up') && true");
  const fresh = await ev(box);
  out.steps.fresh_load_at_narrow = { ...fresh, resizes: resizes() - r0, starts: starts() - s1,
    pass: fresh.panel === 'none' && resizes() - r0 === 0 && starts() - s1 === 0 };

  // 9. A fresh WIDE load that reopens on a remembered view other than
  //    Overview (the Workroom hidden) sends no /hq/resize either: a viewer
  //    whose terminal is not drawn has no size to give the shared session.
  await cdp.send('Emulation.setDeviceMetricsOverride', wide);
  // Let the page still loaded settle first: widening it draws its terminal,
  // and its own fitted resize (correct, from the old page) must not land
  // after the count below starts (a race seen once on 455fca0 at 390).
  await sleep(1500);
  await ev("localStorage.setItem('ss-view', 'mesh'); true");
  r0 = resizes();
  await cdp.send('Page.navigate', { url: target.url });
  await sleep(o.wait);
  const remembered = await ev(box);
  await ev("localStorage.setItem('ss-view', 'overview'); true");
  out.steps.fresh_wide_load_on_another_view = { ...remembered, resizes: resizes() - r0,
    pass: remembered.view === 'mesh' && remembered.host === '0x0' && resizes() - r0 === 0 };

  // 10. The launcher's address with HQ NOT running (review round 1, F1). The
  //     launcher opens `/?start=hq`, and the page then asks the server to start
  //     the shared session at the size it sends. At this narrow width the
  //     terminal is not drawn, so it has no measured size: the page must send
  //     NO /hq/start, and must say on the page that HQ was not started here.
  //     Positive control, the same attempt at 1440x900: exactly one /hq/start,
  //     carrying a fitted size (not xterm's 80x24 default, and the same columns
  //     the drawn terminal has after the load). The harness refuses every
  //     /hq/start (404), so nothing is ever started; only the request counts.
  //     Only /hq/start is counted here. (Until F7 the made-up snapshot said HQ
  //     was running with the switch off; it now follows the switch.) Then HQ
  //     is started elsewhere: once a poll says so, the held line is gone (F7).
  const startBodies = () => report.post_bodies.filter((x) => x.path === '/hq/start');
  const tryLauncher = async (metrics) => {
    await cdp.send('Emulation.setDeviceMetricsOverride', metrics);
    await ev("localStorage.setItem('ss-view', 'overview'); true");
    const n0 = startBodies().length;
    const p0 = starts();
    await cdp.send('Page.navigate', { url: `${target.origin}/?layout=observatory&start=hq` });
    await sleep(o.wait + 1500);
    const seen = await ev(`({ layout: document.documentElement.dataset.layout, view: document.documentElement.dataset.view,
      host: document.getElementById('hq-term').clientWidth + 'x' + document.getElementById('hq-term').clientHeight,
      cols: hq.term ? hq.term.cols : null, rows: hq.term ? hq.term.rows : null, address: location.search,
      held: (() => { const h = document.getElementById('obs-hq-start-held');
        return h && !h.hidden && h.getClientRects().length > 0 ? h.textContent : null; })(),
      note: (document.querySelector('.obs-hq-line-note') || {}).textContent || null })`);
    const bodies = startBodies().slice(n0).map((x) => { try { return JSON.parse(x.body); } catch (_) { return x.body; } });
    return { ...seen, start_posts: starts() - p0, start_bodies: bodies };
  };
  await fetch(`${target.origin}/__harness/hq?running=0`);
  const heldNarrow = await tryLauncher(narrow);
  // F7: HQ is then started elsewhere (the harness switch on); after the next
  // polls the held line is gone, while the page stays where it is.
  await fetch(`${target.origin}/__harness/hq?running=1`);
  await sleep(4500);
  const heldAfterRunning = await ev(`(() => { const h = document.getElementById('obs-hq-start-held');
    return { held_drawn: !!h && !h.hidden && h.getClientRects().length > 0, hq_line: (document.getElementById('obs-hq-line-main') || {}).textContent || null }; })()`);
  await fetch(`${target.origin}/__harness/hq?running=0`);
  const controlWide = await tryLauncher(wide);
  await fetch(`${target.origin}/__harness/hq?running=1`);
  const b = controlWide.start_bodies[0] || {};
  out.steps.launcher_start_not_sent_when_not_drawn = { narrow: heldNarrow, wide_control: controlWide, after_hq_running: heldAfterRunning,
    pass: heldNarrow.layout === 'observatory' && heldNarrow.host === '0x0' && heldNarrow.start_posts === 0
      && heldNarrow.start_bodies.length === 0 && !/start=/.test(heldNarrow.address)
      && /not started/.test(heldNarrow.held || '') && /classic cockpit/.test(heldNarrow.held || '')
      && /classic cockpit/.test(heldNarrow.note || '') && heldAfterRunning.held_drawn === false
      && controlWide.start_posts === 1 && controlWide.start_bodies.length === 1
      && Number.isInteger(b.cols) && Number.isInteger(b.rows) && !(b.cols === 80 && b.rows === 24)
      && b.cols === controlWide.cols && !/^0x|x0$/.test(controlWide.host) && controlWide.held === null };
  await cdp.send('Emulation.setDeviceMetricsOverride', narrow);

  // 11. Terminal queries in the stream (review round 1 follow-up, F5). With
  //     HQ running, the harness sends a cursor position request and a device
  //     attributes request down the open /hq/stream (/__harness/hq-feed), as
  //     the session's own output could. xterm answers such queries by itself,
  //     through the page's input path, so an answer is a POST /hq/input to the
  //     SHARED session. At this narrow width the terminal is not drawn and its
  //     grid was never fitted: the page must send no /hq/input. Controls: at
  //     1440x900 on Overview the same queries ARE answered (at least one
  //     /hq/input); and a terminal fitted at 1440 and then hidden by choosing
  //     another view still answers, as classic's would. Each case shows the
  //     queries reached the page (its stream sequence moved past 1000, the
  //     harness's numbering for fed chunks) and the stream was open.
  const inputs = () => report.posts.filter((x) => x === 'POST /hq/input').length;
  const feedOn = async (metrics, view) => {
    await cdp.send('Emulation.setDeviceMetricsOverride', metrics);
    await ev("localStorage.setItem('ss-view', 'overview'); true");
    await cdp.send('Page.navigate', { url: target.url });
    await sleep(o.wait);
    if (view) {
      await ev(`document.querySelector('.obs-nav[data-view=${view}]').click(); true`);
      await sleep(700);
    }
    const before = await ev(`({ view: document.documentElement.dataset.view,
      host: document.getElementById('hq-term').clientWidth + 'x' + document.getElementById('hq-term').clientHeight,
      cols: hq.term.cols, rows: hq.term.rows, running: hq.running, stream_open: !!hq.es && hq.es.readyState === 1, seq: hq.lastSeq })`);
    const i0 = inputs();
    await fetch(`${target.origin}/__harness/hq-feed?q=cpr,da`);
    await sleep(2500);
    const seqAfter = await ev('hq.lastSeq');
    return { ...before, seq_after: seqAfter, input_posts: inputs() - i0 };
  };
  await fetch(`${target.origin}/__harness/hq?running=1`);
  const qNarrow = await feedOn(narrow, null);
  const qWide = await feedOn(wide, null);
  const qWideHidden = await feedOn(wide, 'mesh');
  await ev("localStorage.setItem('ss-view', 'overview'); true");
  await cdp.send('Emulation.setDeviceMetricsOverride', narrow);
  const reached = (x) => x.running && x.stream_open && x.seq_after >= 1000;
  out.steps.terminal_queries_not_answered_when_never_fitted = { narrow: qNarrow, wide_control: qWide, wide_fitted_then_hidden: qWideHidden,
    pass: reached(qNarrow) && qNarrow.host === '0x0' && qNarrow.input_posts === 0
      && reached(qWide) && !/^0x|x0$/.test(qWide.host) && qWide.input_posts >= 1
      && reached(qWideHidden) && qWideHidden.view === 'mesh' && qWideHidden.host === '0x0' && qWideHidden.input_posts >= 1 };

  out.pass = Object.values(out.steps).every((x) => x.pass);
  console.log(`narrow tour ${o['narrow-tour']}: ` + Object.entries(out.steps).map(([k, v]) => `${k}=${v.pass ? 'pass' : 'FAIL'}`).join(' '));
  return out;
}

async function main() {
  const o = args();
  mkdirSync(o.out, { recursive: true });
  const target = harnessTarget(o.base, o.path);
  if (!isAbsolute(o.scratch) || !existsSync(o.scratch) || !statSync(o.scratch).isDirectory()) {
    fail(`--scratch must be an existing absolute directory: ${o.scratch}`);
  }
  // A fresh profile folder made here, never one a caller names.
  const profile = mkdtempSync(join(realpathSync(o.scratch), 'cdp-profile-'));
  chmodSync(profile, 0o700);

  const child = spawn(o.browser, BROWSER_FLAGS(profile), { stdio: ['ignore', 'ignore', 'pipe'] });
  const report = {
    browser_pid: child.pid, flags: BROWSER_FLAGS('<profile>'), motion: o.motion, wait_ms: o.wait,
    shots: [], requests: [], posts: [], post_bodies: [], foreign_requests: [], tcp_at_start: '', tcp_at_end: '', stopped: null,
  };
  let stderrTail = '';
  child.stderr.on('data', (d) => { stderrTail = (stderrTail + d.toString()).slice(-4000); });

  try {
    // DevToolsActivePort: line 1 the port, line 2 the browser's ws path.
    let portText = null;
    for (let i = 0; i < 100 && portText === null; i++) {
      await sleep(100);
      const f = join(profile, 'DevToolsActivePort');
      if (existsSync(f)) {
        const first = readFileSync(f, 'utf8').split('\n')[0];
        if (first.trim()) portText = first;
      }
    }
    if (portText === null) fail('the browser did not open a debugging port; stderr: ' + stderrTail);
    const port = validatedPort(portText);

    await sleep(6000); // let start-up traffic, if any, try to happen before the first socket read
    const tree = processTree(child.pid);
    report.tcp_at_start = tcpOf(tree);

    // The listening socket must be the browser this script started.
    const owners = listenersOn(port);
    if (!owners.length) fail(`nothing is listening on 127.0.0.1:${port}`);
    const strangers = owners.filter((pid) => !tree.includes(pid));
    if (strangers.length) fail(`127.0.0.1:${port} is held by pid(s) ${strangers.join(',')}, not the browser this script started (${child.pid})`);
    report.debug_port = port;
    report.debug_port_owner_pids = owners;

    if (target.port === String(port)) fail('the harness port and the debugging port are the same');
    // Our own blank target. Nothing else in the browser is attached to, read or closed.
    const newRes = await fetch(`http://127.0.0.1:${port}/json/new?about:blank`, { method: 'PUT' });
    if (!newRes.ok) fail(`/json/new answered HTTP ${newRes.status}`);
    let made;
    try { made = await newRes.json(); } catch (_) { fail('/json/new did not answer JSON'); }
    if (!made || typeof made !== 'object' || Array.isArray(made)) fail('/json/new did not answer one target');
    if (typeof made.id !== 'string' || !/^[A-Fa-f0-9]{16,64}$/.test(made.id)) fail('/json/new gave no usable target id');
    if (made.type !== 'page' || made.url !== 'about:blank') fail(`/json/new made ${made.type} at ${String(made.url).slice(0, 60)}`);
    const pageWs = checkedWs(made.webSocketDebuggerUrl, port, `/devtools/page/${made.id}`);
    report.target_id = made.id;

    const listRes = await fetch(`http://127.0.0.1:${port}/json/list`);
    if (!listRes.ok) fail(`/json/list answered HTTP ${listRes.status}`);
    let list;
    try { list = await listRes.json(); } catch (_) { fail('/json/list did not answer JSON'); }
    if (!Array.isArray(list)) fail('/json/list did not answer a JSON list');
    const ours = list.filter((t) => t && typeof t === 'object' && t.id === made.id);
    if (ours.length !== 1) fail(`/json/list holds ${ours.length} targets with our id, expected exactly 1`);
    if (ours[0].type !== 'page' || ours[0].url !== 'about:blank') fail('our target in /json/list is not a blank page');
    if (checkedWs(ours[0].webSocketDebuggerUrl, port, `/devtools/page/${made.id}`) !== pageWs) fail('our target has a different debugger address in /json/list');
    report.other_targets_seen = list.length - 1;  // counted only; never attached to, read or closed
    const cdp = new CDP(pageWs);
    await cdp.open();
    const base = new URL(o.base);
    cdp.on((m) => {
      if (m.method === 'Network.requestWillBeSent') {
        const u = m.params.request.url;
        report.requests.push(u);
        if (m.params.request.method !== 'GET') {
          report.posts.push(`${m.params.request.method} ${new URL(u).pathname}`);
          // The body of a start or a resize is its size (made-up session only):
          // kept so a check can read what size the page would have sent.
          const path = new URL(u).pathname;
          if (path === '/hq/start' || path === '/hq/resize') {
            report.post_bodies.push({ path, body: m.params.request.postData || null });
          }
        }
        let ok = u.startsWith('data:') || u === 'about:blank';
        try { const p = new URL(u); ok = ok || (p.hostname === base.hostname && p.port === base.port); } catch (_) { /* data: */ }
        if (!ok) report.foreign_requests.push(u);
      }
    });
    await cdp.send('Network.enable');
    await cdp.send('Page.enable');
    await cdp.send('Runtime.enable');
    if (o.motion === 'reduced') {
      await cdp.send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-reduced-motion', value: 'reduce' }] });
    }

    if (o.header) {
      if (!['long', 'short'].includes(o.header)) fail('--header must be long or short');
      await fetch(`${target.origin}/__harness/header?set=${o.header}`);
      report.header = o.header;
    }
    for (const size of o.sizes.split(',')) {
      const [w, h] = size.split('x').map(Number);
      await cdp.send('Emulation.setDeviceMetricsOverride', { width: w, height: h, deviceScaleFactor: 1, mobile: w < 800 });
      for (const state of o.states.split(',')) {
        await fetch(`${target.origin}/__harness/state?set=${encodeURIComponent(state)}`);
        await cdp.send('Page.navigate', { url: target.url });
        await sleep(o.wait);
        if (o['stored-layout']) {
          // S9: a layout remembered in this origin's storage (ss-layout), then
          // the page loaded afresh, as a returning reader would.
          if (!['classic', 'observatory'].includes(o['stored-layout'])) fail('--stored-layout must be classic or observatory');
          await cdp.send('Runtime.evaluate', { expression: `localStorage.setItem('ss-layout', '${o['stored-layout']}')` });
          await cdp.send('Page.navigate', { url: target.url });
          await sleep(o.wait);
        }
        if (o['obs-motion']) {
          // The observatory's own motion setting (S6), set in this origin's
          // storage and then loaded afresh, as a returning reader would.
          if (!['live', 'calm', 'reduced'].includes(o['obs-motion'])) fail('--obs-motion must be live, calm or reduced');
          await cdp.send('Runtime.evaluate', { expression: `localStorage.setItem('ss-motion', '${o['obs-motion']}')` });
          await cdp.send('Page.navigate', { url: target.url });
          await sleep(o.wait);
        }
        if (o.theme) {
          if (!['light', 'dark'].includes(o.theme)) fail('--theme must be light or dark');
          await cdp.send('Runtime.evaluate', { expression: `document.documentElement.setAttribute('data-theme', '${o.theme}')` });
          await sleep(300);
        }
        if (o.mask) {
          // Hide (visibility only, so nothing moves) what differs from run to run.
          if (!/^[#.\w\s,:>\-\[\]="]+$/.test(o.mask)) fail('--mask holds characters a selector list does not need');
          await cdp.send('Runtime.evaluate', {
            expression: `(() => { const st = document.createElement('style');
              st.textContent = ${JSON.stringify(o.mask + ' { visibility: hidden !important; }')};
              document.head.appendChild(st); })()`,
          });
          await sleep(200);
        }
        const m = await cdp.send('Runtime.evaluate', {
          returnByValue: true,
          expression: `(() => { const d = document.documentElement;
            return { scrollWidth: d.scrollWidth, clientWidth: d.clientWidth, scrollHeight: d.scrollHeight,
                     // S9: the layout this shot was drawn in (null = no layout attribute).
                     layout: d.getAttribute('data-layout'),
                     locked: !!document.querySelector('.app.is-locked'),
                     status: (document.getElementById('status-label') || {}).textContent || null,
                     poll: (document.getElementById('poll-status') || {}).textContent || null,
                     clock: (document.getElementById('clock-time') || {}).textContent || null,
                     storage_keys: (() => { try { return Object.keys(localStorage).sort(); } catch (_) { return null; } })(),
                     // Geometry fingerprint: every element with an id (the switch
                     // and the observatory's own elements left out), rounded box,
                     // in document order, hashed. Equal fingerprints = same layout.
                     // The classic footer switch is absolutely placed in the footer's
                     // padding: it must cover neither the poll status nor the text of
                     // the span it sits in (null when the switch is not drawn).
                     switch_overlap: (() => { const sw = document.getElementById('layout-switch');
                       if (!sw || !sw.getClientRects().length) return null;
                       const a = sw.getBoundingClientRect();
                       const hit = (r) => r.width > 0 && r.height > 0 && a.left < r.right && a.right > r.left && a.top < r.bottom && a.bottom > r.top;
                       const rectsOf = (node) => { const rg = document.createRange(); rg.selectNodeContents(node); return Array.from(rg.getClientRects()); };
                       const ps = document.getElementById('poll-status');
                       const text = sw.parentElement && sw.parentElement.firstChild;
                       return { with_poll_status: ps ? rectsOf(ps).some(hit) : false,
                                with_its_span_text: text ? rectsOf(text).some(hit) : false }; })(),
                     // The layout switch's own box (page coordinates), so a
                     // comparison that masks only the switch can say where a
                     // difference lies; and the scroll the viewport shot had.
                     switch_box: (() => { const sw = document.getElementById('layout-switch');
                       if (!sw || !sw.getClientRects().length) return null;
                       const r = sw.getBoundingClientRect();
                       return [r.x, r.y + window.scrollY, r.width, r.height].map(Math.round); })(),
                     scroll_y: Math.round(window.scrollY),
                     // The geometry fingerprint leaves out the observatory's own
                     // elements; in the classic layout none of them may be drawn
                     // (review round 1, F4: the skip is only honest if so).
                     obs_drawn_in_classic: d.getAttribute('data-layout') === 'observatory' ? null
                       : Array.from(document.querySelectorAll('[id^="obs-"], .obs-only'))
                         .filter((e) => e.getClientRects().length > 0).map((e) => e.id || e.className).slice(0, 12),
                     geometry_boxes: (() => { const out = [];
                       for (const e of document.querySelectorAll('body [id]')) {
                         if (e.id === 'layout-switch' || e.id.startsWith('obs-') || e.id.startsWith('latency-')) continue;  // the latency readout is the browser's own measured round trip
                         const r = e.getBoundingClientRect();
                         out.push(e.id + ':' + [r.x, r.y + window.scrollY, r.width, r.height].map(Math.round).join(','));
                       } return out; })() }; })()`,
        });
        const v = m.result.value;
        if (o['expect-layout']) {
          if (!['classic', 'observatory', 'none'].includes(o['expect-layout'])) fail('--expect-layout must be classic, observatory or none');
          const want = o['expect-layout'] === 'none' ? null : o['expect-layout'];
          if (v.layout !== want) fail(`shot ${state} ${w}x${h} was drawn in layout ${v.layout}, expected ${o['expect-layout']}`);
        }
        // Geometry fingerprint: every element with an id (the switch, the
        // observatory's own elements and the latency readout left out), rounded
        // box, in document order.
        { let h = 2166136261; const t = v.geometry_boxes.join(';');
          for (let i = 0; i < t.length; i++) { h ^= t.charCodeAt(i); h = Math.imul(h, 16777619) >>> 0; }
          v.geometry = v.geometry_boxes.length + ':' + h.toString(16); }
        const name = `${o.prefix}_${state}_${w}x${h}`;
        const shot = await cdp.send('Page.captureScreenshot', { format: 'png' });
        writeFileSync(join(o.out, `${name}.png`), Buffer.from(shot.data, 'base64'));
        let full = null;
        if (v.scrollHeight > h + 2) {
          const lm = await cdp.send('Page.getLayoutMetrics');
          const cs = lm.cssContentSize || lm.contentSize;
          const fs = await cdp.send('Page.captureScreenshot', {
            format: 'png', captureBeyondViewport: true,
            clip: { x: 0, y: 0, width: w, height: Math.min(Math.ceil(cs.height), 16000), scale: 1 },
          });
          full = `${name}_fullpage.png`;
          writeFileSync(join(o.out, full), Buffer.from(fs.data, 'base64'));
        }
        // Elements whose right edge passes the viewport: a clipped header does not
        // raise the document's scrollWidth (body has overflow-x: hidden).
        const clipped = await cdp.send('Runtime.evaluate', {
          returnByValue: true,
          expression: `(() => { const W = document.documentElement.clientWidth; const out = [];
            for (const n of document.querySelectorAll('body *')) {
              const r = n.getBoundingClientRect();
              if (r.width && r.height && r.right > W + 1 && getComputedStyle(n).visibility !== 'hidden') {
                out.push((n.id ? '#' + n.id : n.tagName.toLowerCase() + '.' + String(n.className && n.className.baseVal !== undefined ? n.className.baseVal : n.className).split(' ')[0]) + ' right=' + Math.round(r.right));
              }
            } return out.slice(0, 12); })()`,
        });
        let perf = null;
        if (o.perf) {
          const pick = (r) => Object.fromEntries(r.metrics.map((x) => [x.name, x.value]));
          await cdp.send('Performance.enable');
          const a = pick(await cdp.send('Performance.getMetrics'));
          await sleep(Number(o.perf) * 1000);
          const b = pick(await cdp.send('Performance.getMetrics'));
          perf = { window_s: Number(o.perf) };
          for (const k of ['TaskDuration', 'ScriptDuration', 'LayoutDuration', 'RecalcStyleDuration', 'LayoutCount', 'RecalcStyleCount']) {
            perf[k] = +(b[k] - a[k]).toFixed(4);
          }
          perf.task_ms_per_s = +((perf.TaskDuration * 1000) / perf.window_s).toFixed(2);
          await cdp.send('Performance.disable');
        }
        const narrow = o.narrow && w <= 900
          ? (await cdp.send('Runtime.evaluate', { returnByValue: true, expression: NARROW_AUDIT })).result.value : null;
        // --views a,b: the observatory's other views, each captured after a click.
        const viewShots = [];
        for (const view of (o.views ? o.views.split(',') : [])) {
          if (!['overview', 'mesh', 'governance', 'record', 'system'].includes(view)) fail(`unknown view ${view}`);
          const ok = await cdp.send('Runtime.evaluate', { returnByValue: true, expression:
            `(() => { const b = document.querySelector('.obs-nav[data-view=${view}]'); if (!b) return false; b.click(); return true; })()` });
          if (!ok.result.value) { viewShots.push({ view, shown: false }); continue; }
          await sleep(600);
          const vshot = await cdp.send('Page.captureScreenshot', { format: 'png' });
          writeFileSync(join(o.out, `${name}_view-${view}.png`), Buffer.from(vshot.data, 'base64'));
          const edge = await cdp.send('Runtime.evaluate', { returnByValue: true, expression:
            `(() => { const W = document.documentElement.clientWidth; let n = 0;
              for (const e of document.querySelectorAll('body *')) { const r = e.getBoundingClientRect();
                if (r.width && r.height && r.right > W + 1 && getComputedStyle(e).visibility !== 'hidden') n++; } return n; })()` });
          let contrast = null;
          if (o.contrast) {
            await sleep(500);  // the Chronicle reader loads its rows on first open
            contrast = (await cdp.send('Runtime.evaluate', { returnByValue: true, expression: CONTRAST_AUDIT })).result.value;
          }
          const narrowAudit = o.narrow && w <= 900
            ? (await cdp.send('Runtime.evaluate', { returnByValue: true, expression: NARROW_AUDIT })).result.value : null;
          viewShots.push({ view, shown: true, elements_past_right_edge: edge.result.value, contrast, narrow: narrowAudit });
        }
        if (viewShots.length) {
          await cdp.send('Runtime.evaluate', { expression: "document.querySelector('.obs-nav[data-view=overview]') && document.querySelector('.obs-nav[data-view=overview]').click()" });
        }
        report.shots.push({ name, state, width: w, height: h, horizontal_overflow: v.scrollWidth > v.clientWidth, view_shots: viewShots,
          elements_past_right_edge: clipped.result.value, perf, narrow, ...v, fullpage: full });
        console.log(`${name}: layout=${v.layout} overflow=${v.scrollWidth > v.clientWidth} clipped=${clipped.result.value.length} locked=${v.locked} status=${v.status}${perf ? ' task_ms_per_s=' + perf.task_ms_per_s + ' layouts=' + perf.LayoutCount + ' styles=' + perf.RecalcStyleCount : ''}`);
      }
    }
    if (o.tour) report.tour = await runTour(cdp, o, target, report);
    if (o['narrow-tour']) report.narrow_tour = await runNarrowTour(cdp, o, target, report);
    report.tcp_at_end = tcpOf(processTree(child.pid));
    cdp.close();  // the browser is stopped by its own pid below; no Browser-level command is sent
  } finally {
    await sleep(1500);
    let alive = true;
    try { process.kill(child.pid, 0); } catch (_) { alive = false; }
    if (alive) { process.kill(child.pid, 'SIGTERM'); await sleep(1500); }
    try { process.kill(child.pid, 0); report.stopped = 'still alive after SIGTERM'; } catch (_) { report.stopped = alive ? 'stopped by SIGTERM to its own pid' : 'exited before SIGTERM'; }
    report.stderr_tail = stderrTail;
    report.unique_request_urls = [...new Set(report.requests)];
    if (report.stopped !== 'still alive after SIGTERM') {
      try { rmSync(profile, { recursive: true, force: true }); report.profile_removed = true; } catch (_) { report.profile_removed = false; }
    }
    writeFileSync(join(o.out, `${o.prefix}_report.json`), JSON.stringify(report, null, 2));
    console.log(`requests: ${report.requests.length}, foreign: ${report.foreign_requests.length}, browser: ${report.stopped}`);
  }
}

main().catch((e) => { console.error(e.stack || String(e)); process.exit(1); });
