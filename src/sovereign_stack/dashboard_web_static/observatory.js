// Console V3, "the observatory": the second layout of the operations console.
// ---------------------------------------------------------------------------
// Loaded after app.js. The layout itself is chosen by layout.js (in <head>);
// this file wires the switch and arranges the observatory.
//
// Rules this file keeps (Console V3 design, and the console's own):
//   * textContent only, never HTML sinks;
//   * it reads what app.js already fetched (the snapshot app.js keeps in
//     `state.lastSnapshot`, announced by the 'console:poll' event) and never
//     fetches on its own;
//   * the HQ panel (#hq-panel, the terminal inside it, and the column that
//     holds them) is never moved, rebuilt or resized by this file: other views
//     hide that column; they do not touch it;
//   * no new action: nothing here acknowledges, approves, restarts or writes.
//     The only things it stores are this browser's own view and layout choice.

'use strict';

(function () {
  const layout = window.consoleLayout;
  if (!layout) return;  // layout.js missing: the classic page stands as it is
  const root = document.documentElement;
  const byId = (id) => document.getElementById(id);

  // ── The layout switch ─────────────────────────────────────────────────────
  const SWITCH_TEXT = {
    classic: { label: '⇄ observatory', aria: 'Switch to the observatory layout', to: 'observatory' },
    observatory: { label: '⇄ classic cockpit', aria: 'Switch to the classic cockpit layout', to: 'classic' },
  };

  function paintSwitches() {
    const t = SWITCH_TEXT[layout.current()] || SWITCH_TEXT.classic;
    for (const btn of document.querySelectorAll('[data-layout-set]')) {
      btn.textContent = t.label;
      btn.setAttribute('aria-label', t.aria);
      btn.setAttribute('data-layout-set', t.to);
    }
  }

  document.addEventListener('click', (ev) => {
    const btn = ev.target instanceof Element ? ev.target.closest('[data-layout-set]') : null;
    if (!btn) return;
    layout.set(btn.getAttribute('data-layout-set'));
  });

  // ── Where panels go in the observatory ────────────────────────────────────
  // [selector of an existing element, id of the observatory container]. The
  // element keeps its id, its listeners and its renderer; only its parent
  // changes, and a placeholder keeps its classic place for the way back.
  // The HQ panel is never listed and is refused if a selector ever reached it.
  // Where each panel lives follows the Console V3 design: services, latency,
  // Watchman, Guardian and the arrival gate to System; spiral, open threads,
  // the self-model, lineage and the latest chronicle to Chronicle; seats (and,
  // with the mesh view, the service graph) to Mesh; proposals and policies to
  // Governance. HQ and ACTIVITY stay in the Workroom column on Overview.
  const PLACES = [
    ['#attention-strip', 'obs-right-body'],
    ['section.panel-running', 'obs-right-body'],
    ['section.panel-seats', 'obs-view-mesh'],
    ['section.panel-governance', 'obs-view-governance'],
    ['section.panel-chronicle', 'obs-view-record'],
    ['section.panel-threads', 'obs-view-record'],
    ['section.panel-otindex', 'obs-view-record'],
    ['section.panel-spiral', 'obs-view-record'],
    ['section.panel-mirror', 'obs-view-record'],
    ['section.panel-lineage', 'obs-view-record'],
    ['section.panel-svc', 'obs-view-system'],
    ['section.panel-latency', 'obs-view-system'],
    ['section.panel-watchman', 'obs-view-system'],
    ['section.panel-guardian', 'obs-view-system'],
    ['section.panel-arrival', 'obs-view-system'],
  ];
  const placeholders = new Map();  // selector -> the comment left in its classic place

  function holdsTheTerminal(node) {
    const term = byId('hq-term');
    return !!term && (node === term || node.contains(term) || node === byId('hq-panel'));
  }

  function moveIntoObservatory() {
    for (const [sel, containerId] of PLACES) {
      if (placeholders.has(sel)) continue;
      const node = document.querySelector(sel);
      const box = byId(containerId);
      if (!node || !box || holdsTheTerminal(node)) continue;
      const mark = document.createComment(`classic place of ${sel}`);
      node.before(mark);
      placeholders.set(sel, mark);
      box.appendChild(node);
    }
  }

  function moveBackToClassic() {
    for (const [sel] of PLACES.slice().reverse()) {
      const mark = placeholders.get(sel);
      const node = document.querySelector(sel);
      if (mark && node) mark.replaceWith(node);
      placeholders.delete(sel);
    }
  }

  // ── Views ─────────────────────────────────────────────────────────────────
  // The reading view is shown as "Chronicle" (the app's name, 2026-12-08); its
  // key stays 'record', so a view remembered in this browser still resolves.
  const VIEWS = ['overview', 'mesh', 'governance', 'record', 'system'];
  const VIEW_KEY = 'ss-view';

  function savedView() {
    let v = null;
    try { v = localStorage.getItem(VIEW_KEY); } catch (_) { v = null; }
    return VIEWS.includes(v) ? v : 'overview';
  }

  function setView(view, opts) {
    if (!VIEWS.includes(view)) return;
    root.setAttribute('data-view', view);
    for (const btn of document.querySelectorAll('.obs-nav[data-view], .obs-tab[data-view]')) {
      if (btn.getAttribute('data-view') === view) btn.setAttribute('aria-current', 'page');
      else btn.removeAttribute('aria-current');
    }
    if (!(opts && opts.keep)) {
      try { localStorage.setItem(VIEW_KEY, view); } catch (_) { /* storage blocked: this page only */ }
    }
    if (view === 'record') ensureReader();
    if (!(opts && opts.keep) && view !== 'overview' && effectiveMotion() === 'live') {
      const box = document.querySelector(`.obs-view[data-view="${view}"]`);
      if (box) restartClass(box, 'obs-view-enter');
    }
  }

  const rail = byId('obs-rail');
  if (rail) {
    rail.addEventListener('click', (ev) => {
      const btn = ev.target instanceof Element ? ev.target.closest('.obs-nav[data-view]') : null;
      if (btn) setView(btn.getAttribute('data-view'));
    });
    // Arrow keys move between the views' buttons; Enter or Space (the button's
    // own) chooses. Only while focus is on the rail: the terminal's keys are
    // never caught here, and there is no single-key shortcut anywhere.
    rail.addEventListener('keydown', (ev) => {
      const btns = Array.from(rail.querySelectorAll('.obs-nav[data-view]'));
      const i = btns.indexOf(document.activeElement);
      if (i < 0) return;
      let j = null;
      if (ev.key === 'ArrowDown' || ev.key === 'ArrowRight') j = (i + 1) % btns.length;
      else if (ev.key === 'ArrowUp' || ev.key === 'ArrowLeft') j = (i - 1 + btns.length) % btns.length;
      else if (ev.key === 'Home') j = 0;
      else if (ev.key === 'End') j = btns.length - 1;
      if (j === null) return;
      ev.preventDefault();
      btns[j].focus();
    });
  }

  // Focus mode (Ctrl+Shift+F, or the HQ panel's Focus button) gives the
  // Workroom the whole area; from another view it first returns to Overview,
  // where the Workroom lives. At 900 px wide and under (S7) the terminal is
  // not drawn, so there is nothing for focus mode to fill the screen with:
  // it is left at once, through app.js's own hqSetFocus (the terminal's host
  // has no box there, so that sends nothing to the session).
  const NARROW = window.matchMedia('(max-width: 900px)');
  function leaveFocusWhenNarrow() {
    if (layout.current() === 'observatory' && NARROW.matches && document.body.classList.contains('hq-focus')
        && typeof hqSetFocus === 'function') {
      hqSetFocus(false);
      return true;
    }
    return false;
  }
  new MutationObserver(() => {
    if (leaveFocusWhenNarrow()) return;
    if (layout.current() === 'observatory' && document.body.classList.contains('hq-focus')
        && root.getAttribute('data-view') !== 'overview') {
      setView('overview');
    }
  }).observe(document.body, { attributes: true, attributeFilter: ['class'] });
  NARROW.addEventListener('change', leaveFocusWhenNarrow);

  // ── The header's urgent count ─────────────────────────────────────────────
  // Open halts plus open honk signals, both from the signal ledger, and shown
  // ONLY when both are measured numbers. Not a total of every source: that
  // would be mostly the open-thread backlog, which the NEEDS A LOOK strip
  // deliberately never sums.
  //
  // When either source is missing the pill says "unmeasured", never a number:
  // a zero that was not measured would read as "nothing urgent". Its title and
  // accessible name always say what it counts, and which source is missing.
  // The pill is announced (role=status), so it is rewritten only when what it
  // says changes, not on every poll.
  const URGENT_WHAT = 'Urgent = open halts + open honk signals, both from the signal ledger';
  function renderUrgent(snap, ok) {
    const box = byId('obs-urgent');
    if (!box) return;
    const halts = snap ? snap.halts_open : null;
    const hc = snap && snap.honk_counts;
    const honks = hc ? hc.ledger_open : null;
    // Red only for a confirmed fault: an open halt. Open
    // honk signals alone need a look (gold), as the app's gold means.
    let text, title, aria, hot = false, look = false, unmeasured = false, n = null;
    if (Number.isInteger(halts) && Number.isInteger(honks)) {
      n = halts + honks;
      hot = halts > 0;
      look = !hot && honks > 0;
      text = ' urgent';
      title = `${URGENT_WHAT}. Open halts ${halts}, open honk signals ${honks}.`;
      aria = `${n} urgent: open halts ${halts}, open honk signals ${honks}, from the signal ledger`;
    } else {
      unmeasured = true;
      const missing = !ok ? ['the console did not answer']
        : [Number.isInteger(halts) ? null : 'open halts', Number.isInteger(honks) ? null : 'open honk signals']
          .filter(Boolean).map((x) => `${x} not measured`);
      text = 'urgent unmeasured';
      title = `${URGENT_WHAT}. ${missing.join('; ')}, so no count is shown.`;
      aria = `Urgent count unmeasured: ${missing.join(', ')}`;
    }
    const sig = JSON.stringify([n, text, title, hot, look]);
    if (box.dataset.sig === sig && !box.hidden) return;
    box.dataset.sig = sig;
    box.textContent = '';
    if (n !== null) {
      const b = document.createElement('b');
      b.textContent = String(n);
      box.appendChild(b);
    }
    box.appendChild(document.createTextNode(text));
    box.title = title;
    box.setAttribute('aria-label', aria);
    box.classList.toggle('is-hot', hot);
    box.classList.toggle('is-look', look);
    box.classList.toggle('is-unmeasured', unmeasured);
    box.hidden = false;
  }

  // ── The right rail's governance summary ───────────────────────────────────
  // From snapshot.governance as renderGovernance reads it: counts and ages
  // only, never a word of a proposal, and nothing here acts.
  function govLineEl(cls, parts) {
    const line = document.createElement('div');
    line.className = 'obs-gov-line' + (cls ? ' ' + cls : '');
    for (const p of parts) {
      if (p && typeof p === 'object') {
        const b = document.createElement('b');
        b.textContent = p.strong;
        line.appendChild(b);
      } else {
        line.appendChild(document.createTextNode(p));
      }
    }
    return line;
  }

  function ageWord(seconds) {
    if (typeof fmtAge === 'function') return fmtAge(seconds) || 'just now';
    return `${Math.round(seconds)} s`;
  }

  function renderGovSummary(snap, ok) {
    const body = byId('obs-gov-body');
    const note = byId('obs-gov-note');
    if (!body) return;
    body.replaceChildren();
    if (!ok) {
      body.appendChild(govLineEl('is-missing', ['console unreachable']));
      if (note) note.textContent = '—';
      return;
    }
    const g = snap && snap.governance;
    if (!g) {
      body.appendChild(govLineEl('is-missing', ['source unavailable: governance not readable']));
      if (note) note.textContent = 'no data';
      return;
    }
    if (note) note.textContent = g.age_seconds != null ? `${ageWord(g.age_seconds)} old` : '—';
    const p = g.proposals || {};
    if (p.status === 'measured') {
      const qs = Array.isArray(p.queues) ? p.queues : [];
      const oldest = qs.map((q) => q && q.oldest_pending_age_seconds).filter((x) => typeof x === 'number');
      body.appendChild(govLineEl('', [
        { strong: String(p.total_pending) }, ' proposals sitting in queues · ',
        { strong: String(p.total_claim_bearing) }, ' claim-bearing',
      ]));
      body.appendChild(govLineEl('is-quiet', [
        `${qs.length} queue${qs.length === 1 ? '' : 's'}`,
        oldest.length ? ` · oldest waiting ${ageWord(Math.max(...oldest))}` : ' · none waiting',
        p.any_unmeasured ? ' · some queues not measured' : '',
      ]));
    } else {
      body.appendChild(govLineEl('is-missing', [`proposals: ${p.reason || 'not measured'}`]));
    }
    const pol = g.policies || {};
    if (pol.status === 'measured') {
      body.appendChild(govLineEl('', [{ strong: String(pol.active_count) }, ' standing policies']));
    } else {
      body.appendChild(govLineEl('is-missing', [`policies: ${pol.reason || 'not measured'}`]));
    }
  }

  // ── WATCHMAN: an unknown reading is said to be unknown ────────────────────
  // The classic renderer (app.js renderWatchman) prints "all quiet" whenever
  // there are no sweeps, whatever the summary's status says. The observatory
  // does not say a calm word about a reading it does not have: when the
  // status is "unknown" or there are no sweeps, it adds its own line (an
  // obs-only element, so the classic layout never draws it) and hides the
  // classic line (observatory.css). app.js rebuilds the list on every poll and
  // this runs after it, on the same 'console:poll'.
  function renderWatchmanState(snap) {
    const list = byId('watchman-list');
    const summary = byId('wm-summary');
    if (!list) return;
    for (const old of document.querySelectorAll('.obs-wm-state')) old.remove();
    // No watchman key at all: app.js prints "all quiet" for that too.
    const wm = (snap && snap.watchman) || null;
    const sweeps = wm && Array.isArray(wm.sweeps) ? wm.sweeps : [];
    const status = wm && wm.summary ? wm.summary.status : null;
    const unknown = status === 'unknown' || status == null;
    if (!unknown && sweeps.length) return;
    const line = document.createElement('div');
    line.className = 'obs-only obs-wm-state obs-wm-unknown';
    if (!wm) line.textContent = 'state unknown: no watchman reading in this snapshot';
    else if (sweeps.length) line.textContent = 'state unknown: the watchman summary gives no status';
    else line.textContent = 'state unknown: no sweep data yet';
    list.prepend(line);
    if (summary) {
      const s = document.createElement('span');
      s.className = 'obs-only obs-wm-state';
      s.textContent = ' · state unknown';
      summary.appendChild(s);
    }
  }

  // ── NEEDS A LOOK in the observatory: unknown is neutral, red is a fault ───
  // app.js draws every "issue" segment of the strip with one class, is-issue,
  // in the fault colour: a real guardian issue, a ledger error, an
  // unreachable console, and also a source that is unavailable, blind or
  // unmeasured. In the observatory only, a segment whose word is one of the
  // console's own unknown words (app.js renderAttentionStrip's fixed
  // vocabulary) is marked obs-unknown and drawn neutral, with its word. The
  // strip is the app's gold notice only when something in it needs a look: a
  // number above zero, an old item, or an issue that is not an unknown.
  const UNKNOWN_WORDS = new Set(['unavailable', 'blind', 'unmeasured', 'guardian unavailable', 'watchman unavailable']);
  function renderAttentionTone() {
    const strip = byId('attention-strip');
    if (!strip) return;
    let needsLook = false;
    for (const seg of strip.querySelectorAll('.att-seg')) {
      const b = seg.querySelector('b');
      const word = b ? b.textContent.trim() : '';
      const unknown = seg.classList.contains('is-issue') && UNKNOWN_WORDS.has(word);
      seg.classList.toggle('obs-unknown', unknown);
      if (unknown) continue;
      if (seg.classList.contains('is-issue') || seg.classList.contains('is-old')) needsLook = true;
      else if (/^\d+$/.test(word) && Number(word) > 0) needsLook = true;
    }
    strip.classList.toggle('obs-needs-look', needsLook);
  }

  // ── Guardian: the expected-listeners line (review round 1, F3) ──────────
  // app.js draws "expected listeners: <status>" (or the reader's note) with
  // one class, spi-foot is-missing, for every status but "found". The real
  // statuses (guardian_tools.load_expected_listeners and _evaluate_status):
  // "absent" (no file yet) and "not_supplied" (no reading given) are an
  // unknown, neutral (observatory.css §13); "unreadable:<reason>" and
  // "malformed:<reason>" mean the file is there and broken, a fault the
  // server reports, so the line keeps the fault red (obs-fault).
  function toneExpectedListeners(snap) {
    const foot = document.querySelector('.panel-guardian .spi-foot.is-missing');
    if (!foot) return;
    const exp = snap && snap.guardian && snap.guardian.expected_listeners;
    const status = exp && typeof exp.status === 'string' ? exp.status : '';
    foot.classList.toggle('obs-fault', /^(unreadable|malformed):/.test(status));
  }

  // ── The held start line (review round 1 follow-up, F7) ────────────────
  // app.js hqStart shows #obs-hq-start-held when this page was asked to start
  // HQ and could not (its terminal not drawn). Once a good poll says HQ is
  // running (started from another window, or from the classic cockpit), the
  // line would tell the person to start what is already running: it goes.
  function clearHeldStart(snap) {
    const held = byId('obs-hq-start-held');
    const hp = snap && snap.hq_panel;
    if (held && !held.hidden && hp && hp.running === true) held.hidden = true;
  }

  // The HQ panel's comms line: app.js draws "comms unavailable" (no comms
  // reading at all) with is-stale, in gold. In the observatory an unknown is
  // neutral, so that wording is marked obs-unknown. app.js rewrites the
  // line's class from /hq/status, which can land after 'console:poll', so a
  // MutationObserver re-marks it whenever the line changes.
  const comms = byId('hq-comms');
  function markComms() {
    if (!comms) return;
    const unknown = layout.current() === 'observatory' && comms.textContent.startsWith('comms unavailable');
    if (comms.classList.contains('obs-unknown') !== unknown) comms.classList.toggle('obs-unknown', unknown);
  }
  if (comms) {
    new MutationObserver(markComms).observe(comms, { attributes: true, attributeFilter: ['class'], childList: true, characterData: true, subtree: true });
  }

  // ── MESH (S4): services and registered seats, as the payload has them ─────
  // Two bands, two kinds of node: a SERVICE from this console's connectivity
  // probe (snapshot.connectivity.endpoints) and a REGISTERED SEAT from the seat
  // registry (snapshot.seats.seats). Nothing else is drawn:
  //   * NO line joins any two nodes. The payload holds no relationship between
  //     a seat and a service, or between two services (the classic graph's
  //     hub is chosen by the name "bridge", which is inferring from a name);
  //   * no host, model, GPU/load, last-seen or dependency is drawn or
  //     guessed: the detail pane says "not measured" for each, because the
  //     payload has none of them (the registry's last_seen is null);
  //   * a seat is never coloured as healthy: the registry says enabled or
  //     disabled, which is not a live reading.
  // Nodes are real buttons, built once and updated in place by key, so focus
  // and the selection survive every poll; selecting one changes only this
  // view. Ages come from the payload (never the browser's clock).
  const mesh = { card: null, bands: {}, detail: null, note: null, nodes: new Map(), selected: null, last: null };
  const SVC_WORD = { ok: 'ok', degraded: 'degraded', stale: 'stale', down: 'down', unknown: 'unknown' };
  const SVC_TONE = { ok: 'obs-st-ok', degraded: 'obs-st-warn', stale: 'obs-st-warn', down: 'obs-st-fault' };
  const NOT_IN_PAYLOAD = ['host', 'model placement', 'GPU and load', 'dependencies'];

  function mk(tag, cls, text) {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = String(text);
    return n;
  }

  function buildMesh() {
    const host = byId('obs-view-mesh');
    if (!host || mesh.card) return;
    const card = mk('section', 'panel obs-mesh');
    card.setAttribute('aria-labelledby', 'obs-h-meshmap');
    const head = mk('div', 'panel-head');
    const title = mk('span', 'panel-title', 'Services and seats');
    title.id = 'obs-h-meshmap';
    mesh.note = mk('span', 'panel-note', '—');
    head.append(title, mesh.note);
    const body = mk('div', 'obs-mesh-body');
    const map = mk('div', 'obs-mesh-map');
    for (const [key, label, source] of [
      ['svc', 'Services', "this console's connectivity probe"],
      ['seat', 'Registered seats', 'the seat registry'],
    ]) {
      const band = mk('div', 'obs-mesh-band obs-mesh-band-' + key);
      const bh = mk('div', 'obs-mesh-band-head');
      bh.append(mk('span', 'obs-mesh-band-title', label), mk('span', 'obs-mesh-band-src', 'from ' + source));
      const grid = mk('div', 'obs-mesh-grid');
      grid.setAttribute('role', 'group');
      grid.setAttribute('aria-label', label);
      const missing = mk('div', 'obs-mesh-missing');
      missing.hidden = true;
      band.append(bh, grid, missing);
      map.appendChild(band);
      mesh.bands[key] = { grid, missing };
    }
    mesh.detail = mk('aside', 'obs-mesh-detail');
    mesh.detail.setAttribute('aria-live', 'polite');
    mesh.detail.setAttribute('aria-label', 'Selected node');
    body.append(map, mesh.detail);
    card.append(head, body);
    host.prepend(card);
    mesh.card = card;
    map.addEventListener('click', (ev) => {
      const btn = ev.target instanceof Element ? ev.target.closest('.obs-mesh-node') : null;
      if (!btn) return;
      mesh.selected = mesh.selected === btn.dataset.key ? null : btn.dataset.key;
      paintSelection();
      renderMeshDetail();
    });
    // Arrow keys move along the nodes (both bands, in order); Enter or Space,
    // the button's own, selects. Only while focus is on a node.
    map.addEventListener('keydown', (ev) => {
      const all = Array.from(map.querySelectorAll('.obs-mesh-node'));
      const i = all.indexOf(document.activeElement);
      if (i < 0) return;
      let j = null;
      if (ev.key === 'ArrowRight' || ev.key === 'ArrowDown') j = (i + 1) % all.length;
      else if (ev.key === 'ArrowLeft' || ev.key === 'ArrowUp') j = (i - 1 + all.length) % all.length;
      else if (ev.key === 'Home') j = 0;
      else if (ev.key === 'End') j = all.length - 1;
      if (j === null) return;
      ev.preventDefault();
      all[j].focus();
    });
    renderMeshDetail();
  }

  // One band: nodes keyed, created once, updated in place, removed when the
  // payload no longer names them. Order is fixed by the payload's order and
  // only re-applied if it changed (moving a focused button would blur it).
  function renderBand(band, items) {
    const grid = mesh.bands[band].grid;
    const want = items.map((x) => x.key);
    for (const btn of Array.from(grid.children)) {
      if (!want.includes(btn.dataset.key)) { mesh.nodes.delete(btn.dataset.key); btn.remove(); }
    }
    for (const it of items) {
      let btn = mesh.nodes.get(it.key);
      if (!btn) {
        btn = mk('button', 'obs-mesh-node obs-mesh-' + band);
        btn.type = 'button';
        btn.dataset.key = it.key;
        btn.append(mk('span', 'obs-mesh-shape'), mk('span', 'obs-mesh-name'), mk('span', 'obs-mesh-word'));
        btn.setAttribute('aria-pressed', 'false');
        mesh.nodes.set(it.key, btn);
        grid.appendChild(btn);
      }
      btn.querySelector('.obs-mesh-name').textContent = it.name;
      btn.querySelector('.obs-mesh-word').textContent = it.word;
      btn.className = 'obs-mesh-node obs-mesh-' + band + (it.tone ? ' ' + it.tone : '');
      btn.setAttribute('aria-label', `${it.name}, ${band === 'svc' ? 'service' : 'registered seat'}, ${it.word}`);
    }
    const order = Array.from(grid.children).map((b) => b.dataset.key);
    if (order.join('\n') !== want.join('\n')) {
      const focused = document.activeElement;
      for (const k of want) grid.appendChild(mesh.nodes.get(k));
      if (focused && grid.contains(focused)) focused.focus();
    }
  }

  function bandMissing(band, text) {
    const m = mesh.bands[band].missing;
    m.hidden = !text;
    m.textContent = text || '';
  }

  function paintSelection() {
    if (mesh.selected && !mesh.nodes.has(mesh.selected)) mesh.selected = null;
    for (const [k, btn] of mesh.nodes) btn.setAttribute('aria-pressed', k === mesh.selected ? 'true' : 'false');
  }

  function renderMesh(snap, ok) {
    if (!mesh.card) buildMesh();
    if (!mesh.card) return;
    mesh.last = ok ? snap : null;
    mesh.card.classList.toggle('obs-mesh-unreachable', !ok);
    if (!ok) {
      // No old colour beside "unreachable": every node says it has no reading.
      for (const btn of mesh.nodes.values()) {
        btn.querySelector('.obs-mesh-word').textContent = 'no reading';
        btn.className = btn.className.replace(/\s?obs-st-[a-z]+/g, '');
      }
      mesh.note.textContent = 'console unreachable';
      renderMeshDetail();
      return;
    }
    const conn = snap && snap.connectivity;
    const eps = conn && Array.isArray(conn.endpoints) ? conn.endpoints : null;
    if (!eps) {
      renderBand('svc', []);
      bandMissing('svc', 'Services not measured: this snapshot has no connectivity reading.');
    } else {
      renderBand('svc', eps.filter((e) => e && typeof e.name === 'string').map((e) => ({
        key: 'svc:' + e.name, name: e.name, word: SVC_WORD[e.status] || 'unknown', tone: SVC_TONE[e.status] || '',
      })));
      bandMissing('svc', eps.length ? '' : 'The connectivity probe lists no services.');
    }
    const seats = snap && snap.seats;
    if (!seats) {
      renderBand('seat', []);
      bandMissing('seat', 'Seat registry: source unavailable (no seats reading in this snapshot).');
    } else if (seats.status !== 'measured' || !Array.isArray(seats.seats)) {
      renderBand('seat', []);
      bandMissing('seat', `Seat registry ${seats.status || 'not measured'}${seats.reason ? ': ' + seats.reason : ''}.`);
    } else {
      renderBand('seat', seats.seats.filter((s) => s && typeof s.name === 'string').map((s) => ({
        key: 'seat:' + s.name, name: s.name, word: s.enabled === true ? 'enabled' : s.enabled === false ? 'disabled' : 'not stated', tone: 'obs-st-seat',
      })));
      bandMissing('seat', seats.seats.length ? (seats.seats_truncated ? 'The registry list was cut short by the server.' : '')
        : 'The registry names no seats.');
    }
    const n = (eps ? eps.length : 0) + (seats && Array.isArray(seats.seats) ? seats.seats.length : 0);
    mesh.note.textContent = `${n} node${n === 1 ? '' : 's'} · no links drawn: the payload measures none`;
    paintSelection();
    renderMeshDetail();
  }

  function detailRow(dl, name, value) {
    dl.appendChild(mk('dt', null, name));
    const missing = value === null || value === undefined || value === '';
    dl.appendChild(mk('dd', missing ? 'obs-nm' : null, missing ? 'not measured' : value));
  }

  function renderMeshDetail() {
    const box = mesh.detail;
    if (!box) return;
    box.replaceChildren();
    const snap = mesh.last;
    if (!snap && mesh.card && mesh.card.classList.contains('obs-mesh-unreachable')) {
      box.append(mk('p', 'obs-mesh-hint', 'The console did not answer this poll; nothing here is current.'));
      return;
    }
    if (!mesh.selected || !snap) {
      box.append(mk('p', 'obs-mesh-hint', 'Select a node (click it, or Tab to it and press Enter) to see what was measured.'));
      return;
    }
    const [kind, ...rest] = mesh.selected.split(':');
    const name = rest.join(':');
    const dl = mk('dl', 'obs-mesh-fields');
    const absent = NOT_IN_PAYLOAD.slice();
    if (kind === 'svc') {
      const conn = snap.connectivity || {};
      const e = (conn.endpoints || []).find((x) => x && x.name === name);
      if (!e) { box.append(mk('p', 'obs-mesh-hint', 'That service is not in this snapshot.')); return; }
      const tel = (snap.service_telemetry || {})[name] || {};
      box.append(mk('div', 'obs-mesh-kind', 'Service'), mk('h3', 'obs-mesh-title', name));
      detailRow(dl, 'Status', SVC_WORD[e.status] || e.status || null);
      detailRow(dl, 'Kind', e.kind);
      detailRow(dl, 'launchd label', e.label);
      detailRow(dl, 'launchd state', e.launchctl_state);
      detailRow(dl, 'PID', e.pid);
      detailRow(dl, 'Last exit code', e.last_exit_code);
      detailRow(dl, 'HTTP', e.http_status != null ? `${e.http_status}${e.http_ok === true ? ' (answered)' : ''}` : (e.http_error || null));
      detailRow(dl, 'Log age', e.log_age_seconds != null ? ageWord(e.log_age_seconds) : null);
      detailRow(dl, 'Probe p95', tel.p95_probe_ms != null ? `${tel.p95_probe_ms} ms` : null);
      detailRow(dl, 'Uptime', tel.current_uptime_seconds != null ? ageWord(tel.current_uptime_seconds) : null);
      detailRow(dl, 'Restarts', tel.restart_count);
      const lag = typeof conn.timestamp === 'number' && typeof snap.timestamp === 'number'
        ? Math.max(0, snap.timestamp - conn.timestamp) : null;
      detailRow(dl, 'Source', lag == null ? null : `connectivity probe, read ${ageWord(lag)} before this snapshot`);
      absent.splice(1, 0, 'last seen');
      box.append(dl);
      for (const note of Array.isArray(e.notes) ? e.notes : []) box.append(mk('p', 'obs-mesh-note', note));
    } else {
      const reg = snap.seats || {};
      const s = (Array.isArray(reg.seats) ? reg.seats : []).find((x) => x && x.name === name);
      if (!s) { box.append(mk('p', 'obs-mesh-hint', 'That seat is not in this snapshot.')); return; }
      box.append(mk('div', 'obs-mesh-kind', 'Registered seat'), mk('h3', 'obs-mesh-title', name));
      detailRow(dl, 'Enabled', s.enabled === true ? 'yes' : s.enabled === false ? 'no' : null);
      detailRow(dl, 'Scope', Array.isArray(s.scope) && s.scope.length ? s.scope.join(', ') : null);
      detailRow(dl, 'Last seen', s.last_seen != null ? String(s.last_seen) : null);
      detailRow(dl, 'Source', `${reg.source || 'seat registry'}${reg.age_seconds != null ? `, read ${ageWord(reg.age_seconds)} ago` : ''}`);
      box.append(dl);
      if (s.last_seen == null) {
        absent.splice(1, 0, 'last seen');
        if (reg.last_seen_note) box.append(mk('p', 'obs-mesh-note', reg.last_seen_note));
      }
    }
    box.append(mk('p', 'obs-mesh-absent', `Not in the payload, so not measured: ${absent.join(', ')}.`));
  }

  // ── CHRONICLE READER (S5): the chronicle read in the page ─────────────────
  // The explorer's reader (explorer.js, the same script the /explorer page
  // runs) built into the Chronicle view, so reading the chronicle never leaves
  // the console page and never remounts the HQ terminal. It is built the first
  // time the Chronicle view opens in the observatory, never in the classic
  // layout, so a classic load sends no /explorer/api request. It uses only the
  // explorer's own GET routes; what a lived entry or a protected record shows
  // is what the server sends. When the explorer switch is off the reader says
  // so (sayOff). Its ids carry the obs- prefix.
  //
  // Its script and styles (/static/explorer.js and /static/explorer.css, the
  // /explorer page's own) are loaded here, the first time, rather than named
  // in index.html: with the switch off the console page must carry no trace
  // of the explorer (tests/test_dashboard_explorer.py, 2026-12-02), and a
  // classic load then never fetches them. /static/ is served whatever the
  // switch says, so the reader can say when the explorer is off.
  let reader = null;
  let readerLoading = false;
  function loadReaderFiles() {
    if (readerLoading) return;
    readerLoading = true;
    const css = document.createElement('link');
    css.rel = 'stylesheet';
    css.href = '/static/explorer.css';
    document.head.appendChild(css);
    const js = document.createElement('script');
    js.src = '/static/explorer.js';
    js.addEventListener('load', () => ensureReader());
    js.addEventListener('error', () => {
      readerLoading = false;
      const host = byId('obs-view-record');
      if (host && !host.querySelector('.obs-reader-failed')) {
        host.prepend(mk('p', 'panel-missing obs-reader-failed', 'The chronicle reader could not be loaded from this console.'));
      }
    });
    document.body.appendChild(js);
  }
  function ensureReader() {
    if (reader || layout.current() !== 'observatory') return;
    const api = window.ChronicleExplorer;
    const host = byId('obs-view-record');
    if (!host) return;
    if (!api) { loadReaderFiles(); return; }
    for (const old of host.querySelectorAll('.obs-reader-failed')) old.remove();
    const card = mk('section', 'panel obs-reader');
    card.setAttribute('aria-labelledby', 'obs-h-reader');
    const head = mk('div', 'panel-head');
    const title = mk('span', 'panel-title', 'Read the chronicle');
    title.id = 'obs-h-reader';
    head.append(title, mk('span', 'panel-note', 'read only · the explorer\'s own routes'));
    const body = mk('div', 'obs-reader-body');
    card.append(head, body);
    host.prepend(card);
    api.build(body, 'obs-');
    reader = api.mount(body, { prefix: 'obs-', sayOff: true, revealOnOpen: true });
  }

  // ── MOTION (S6): Live, Calm, Reduced ──────────────────────────────────────
  // The observatory moves only for what was measured to change, and only as
  // much as the chosen setting allows. Kept in this browser as ss-motion.
  //   * Live:    the cues below, a short fade when a view is chosen, and the
  //              ambient aurora when its own toggle is on.
  //   * Calm:    only the essential change cues (a status word fading in when
  //              a measured status changed; a newly observed event fading in);
  //              no ring, no view fade, no ambient motion.
  //   * Reduced: nothing moves.
  // The system's reduced-motion setting always wins over the choice here.
  // Cues are for MEASURED changes only, between two successive polls of this
  // page: never on the first poll, never for history, never after a hidden
  // tab or a layout switch (the next poll only sets a new baseline, so no
  // missed change is replayed). No edge ever moves: the payload attributes no
  // activity to an edge, and the observatory draws no edge. Every animation
  // here touches opacity and transform only (observatory.css §9).
  const MOTIONS = ['live', 'calm', 'reduced'];
  const MOTION_KEY = 'ss-motion';
  // The default: Calm. Set by the second V3 builder, 2026-12-08: Calm keeps
  // every measured change visible and moves nothing else, so a console left
  // open all day stays still; Live is one click away. HQ may choose Live.
  const MOTION_DEFAULT = 'calm';
  const osReduced = window.matchMedia ? window.matchMedia('(prefers-reduced-motion: reduce)') : null;

  function chosenMotion() {
    let m = null;
    try { m = localStorage.getItem(MOTION_KEY); } catch (_) { m = null; }
    return MOTIONS.includes(m) ? m : MOTION_DEFAULT;
  }
  function effectiveMotion() {
    return osReduced && osReduced.matches ? 'reduced' : chosenMotion();
  }
  function applyMotion() {
    const eff = effectiveMotion();
    const chosen = chosenMotion();
    if (layout.current() === 'observatory') root.setAttribute('data-motion', eff);
    else root.removeAttribute('data-motion');
    for (const btn of document.querySelectorAll('[data-motion-set]')) {
      const m = btn.getAttribute('data-motion-set');
      btn.setAttribute('aria-checked', m === chosen ? 'true' : 'false');
      btn.tabIndex = m === chosen ? 0 : -1;
    }
    const note = byId('obs-motion-note');
    if (note) note.hidden = !(osReduced && osReduced.matches);
  }
  function setMotion(m) {
    if (!MOTIONS.includes(m)) return;
    try { localStorage.setItem(MOTION_KEY, m); } catch (_) { /* storage blocked: this page only */ }
    applyMotion();
    cue.baseline = true;  // a change of setting starts from what is shown now
  }
  document.addEventListener('click', (ev) => {
    const btn = ev.target instanceof Element ? ev.target.closest('[data-motion-set]') : null;
    if (btn) setMotion(btn.getAttribute('data-motion-set'));
  });
  const motionGroup = document.querySelector('.obs-motion');
  if (motionGroup) {
    // A radio group: the arrow keys move the choice, as a radio group does.
    motionGroup.addEventListener('keydown', (ev) => {
      const btns = Array.from(motionGroup.querySelectorAll('[data-motion-set]'));
      const i = btns.indexOf(document.activeElement);
      if (i < 0) return;
      let j = null;
      if (ev.key === 'ArrowRight' || ev.key === 'ArrowDown') j = (i + 1) % btns.length;
      else if (ev.key === 'ArrowLeft' || ev.key === 'ArrowUp') j = (i - 1 + btns.length) % btns.length;
      if (j === null) return;
      ev.preventDefault();
      setMotion(btns[j].getAttribute('data-motion-set'));
      btns[j].focus();
    });
  }
  if (osReduced && osReduced.addEventListener) osReduced.addEventListener('change', applyMotion);

  // ── Change cues ──
  // cue.baseline: the next poll only records what it sees. Set at load, by a
  // hidden tab, by a layout switch and by a change of setting.
  const cue = { baseline: true, status: new Map(), overall: null, newestTs: null, entered: new Set() };
  // CUE_CAP: rings started by one poll. Set by the second V3 builder,
  // 2026-12-08, from the design's "bounded animation concurrency": the made-up
  // stale state changes 2 services and the down state 4, and 6 lets a whole
  // small house change at once without a wall of rings. Not measured on the
  // live console. Reached: the remaining changed nodes still show their new
  // word and colour at once, without a ring.
  const CUE_CAP = 6;
  // ENTER_CAP: newly observed feed rows faded in by one poll. Same author and
  // date; the feed is capped by the server, and more than 8 new rows in 3 s is
  // a burst no fade helps to read. Reached: the rest appear without a fade.
  const ENTER_CAP = 8;
  document.addEventListener('visibilitychange', () => { if (document.hidden) cue.baseline = true; });

  function restartClass(node, cls) {
    node.classList.remove(cls);
    void node.offsetWidth;  // a new animation for a new change, not the old one resumed
    node.classList.add(cls);
  }

  function runCues(snap) {
    const eff = effectiveMotion();
    const eps = snap && snap.connectivity && Array.isArray(snap.connectivity.endpoints) ? snap.connectivity.endpoints : [];
    const overall = snap && snap.connectivity ? snap.connectivity.overall : null;
    const feed = snap && Array.isArray(snap.feed) ? snap.feed : [];
    const newest = feed.reduce((m, ev) => (typeof ev.ts === 'number' && ev.ts > m ? ev.ts : m), -Infinity);
    const changed = [];
    for (const e of eps) {
      if (!e || typeof e.name !== 'string') continue;
      const before = cue.status.get(e.name);
      if (!cue.baseline && before !== undefined && before !== e.status) changed.push(e.name);
      cue.status.set(e.name, e.status);
    }
    const overallChanged = !cue.baseline && cue.overall !== null && overall !== cue.overall;
    cue.overall = overall;
    const baselineTs = cue.newestTs;
    if (cue.baseline || cue.newestTs === null) {
      cue.newestTs = Number.isFinite(newest) ? newest : null;
      cue.baseline = false;
      return;
    }
    if (Number.isFinite(newest) && newest > cue.newestTs) cue.newestTs = newest;
    if (eff === 'reduced') return;
    let rings = 0;
    for (const name of changed) {
      const node = mesh.nodes.get('svc:' + name);
      if (!node) continue;
      restartClass(node, 'obs-cue-word');
      if (eff === 'live' && rings < CUE_CAP) { restartClass(node, 'obs-cue-ring'); rings += 1; }
    }
    const pill = byId('status-pill');
    if (overallChanged && pill) {
      restartClass(pill, 'obs-cue-word');
      if (eff === 'live') restartClass(pill, 'obs-cue-ring');
    }
    // Feed rows: app.js rebuilds them on every poll. A row is entered once,
    // the first poll it is seen on, and only if it is newer than everything
    // the page had already seen.
    let entered = 0;
    for (const row of document.querySelectorAll('#feed > .feed-row[data-ts]')) {
      const ts = Number(row.dataset.ts);
      if (!(ts > baselineTs) || cue.entered.has(ts) || entered >= ENTER_CAP) continue;
      cue.entered.add(ts);
      row.classList.add('obs-enter');
      entered += 1;
    }
    // Memory bound on the stamps already entered (same author and date): the
    // server caps the feed far below 500, so the newest 200 kept on reaching
    // it cover every row still shown; an older stamp cannot come back newer
    // than the baseline, so dropping it changes nothing on screen.
    if (cue.entered.size > 500) cue.entered = new Set(Array.from(cue.entered).slice(-200));
  }

  // ── A failed poll: the last reading, shown as last known (review round 1, F2)
  // On a failed poll app.js redraws only the header, NEEDS A LOOK, WHAT IS
  // RUNNING and the HQ notes; every other panel keeps the last good poll's
  // reading. In the observatory each such panel is marked last known: a line
  // saying so, and every tint in it neutral (observatory.css §12). The panels
  // this file or app.js redraws on a failure are left out: the HQ panel (never
  // touched here), WHAT IS RUNNING, the governance summary, the Mesh card and
  // the chronicle reader (its own reads). The incident strip is neutral too,
  // with no line added (a line there would move the Workroom, and so the
  // terminal). The next good poll clears all of it.
  const LAST_KNOWN_LINE = 'last known reading: the console did not answer the latest poll, so nothing here is current';
  const LAST_KNOWN_SKIP = '#hq-panel, .panel-hq, .panel-running, .obs-gov-summary, .obs-mesh, .obs-reader';
  // The outcome of the latest poll, kept in both layouts: a switch into the
  // observatory after a failed poll must not draw the old snapshot as current.
  let lastPollOk = null;

  function markLastKnown(on) {
    if (on) root.setAttribute('data-obs-poll', 'failed');
    else root.removeAttribute('data-obs-poll');
    const strip = byId('incident-strip');
    if (strip) strip.classList.toggle('obs-last-known', on);
    for (const sec of document.querySelectorAll('#obs-views section.panel, #obs-right section.panel, .col-center > section.panel')) {
      if (sec.matches(LAST_KNOWN_SKIP)) continue;
      sec.classList.toggle('obs-last-known', on);
      const line = sec.querySelector(':scope > .obs-last-known-line');
      if (on && !line) {
        const p = mk('p', 'obs-only obs-last-known-line', LAST_KNOWN_LINE);
        const head = sec.querySelector(':scope > .panel-head');
        if (head) head.after(p); else sec.prepend(p);
      } else if (!on && line) {
        line.remove();
      }
    }
  }

  function onPoll(ev) {
    const ok = !!(ev && ev.detail && ev.detail.ok);
    lastPollOk = ok;
    if (layout.current() !== 'observatory') return;
    const snap = ok && typeof state !== 'undefined' ? state.lastSnapshot : null;
    markLastKnown(!ok);
    renderUrgent(snap, ok);
    renderGovSummary(snap, ok);
    renderAttentionTone();
    markComms();
    renderMesh(snap, ok);
    if (ok) runCues(snap);
    else cue.baseline = true;  // after a failed poll the next one only records
    if (ok) renderWatchmanState(snap);
    if (ok) toneExpectedListeners(snap);
    if (ok) clearHeldStart(snap);
  }
  document.addEventListener('console:poll', onPoll);

  // ── PHONE AND TABLET (S7) ─────────────────────────────────────────────────
  // At 900 px wide and under (observatory.css §11) the views are chosen from
  // a bottom tab bar, the HQ terminal is not drawn, and the HQ status line the
  // header already shows takes its place. The breakpoint is held in one
  // place for the script, NARROW above, the same as the stylesheet's.
  const tabbar = byId('obs-tabbar');
  if (tabbar) {
    tabbar.addEventListener('click', (ev) => {
      const btn = ev.target instanceof Element ? ev.target.closest('.obs-tab[data-view]') : null;
      if (btn) setView(btn.getAttribute('data-view'));
    });
    // Arrow keys, Home and End move along the bar, as on the rail; Enter or
    // Space (the button's own) chooses. No single-key shortcut.
    tabbar.addEventListener('keydown', (ev) => {
      const btns = Array.from(tabbar.querySelectorAll('.obs-tab[data-view]'));
      const i = btns.indexOf(document.activeElement);
      if (i < 0) return;
      let j = null;
      if (ev.key === 'ArrowRight' || ev.key === 'ArrowDown') j = (i + 1) % btns.length;
      else if (ev.key === 'ArrowLeft' || ev.key === 'ArrowUp') j = (i - 1 + btns.length) % btns.length;
      else if (ev.key === 'Home') j = 0;
      else if (ev.key === 'End') j = btns.length - 1;
      if (j === null) return;
      ev.preventDefault();
      btns[j].focus();
    });
  }

  // The HQ status line, mirrored from the header's own two lines (app.js
  // renderHqHeader writes them from the snapshot and from /hq/status, which
  // can land after 'console:poll', so a MutationObserver follows them).
  // Text only; the tone follows the header's own class: working = mint (an
  // observed activity), DOWN = the fault red, a stale chat.db probe = gold,
  // anything else neutral.
  const hqMain = byId('stat-hq-main');
  const hqSub = byId('stat-hq-sub');
  function mirrorHqLine() {
    const m = byId('obs-hq-line-main');
    const s = byId('obs-hq-line-sub');
    if (!m || !s || !hqMain || !hqSub) return;
    if (m.textContent !== hqMain.textContent) m.textContent = hqMain.textContent;
    if (s.textContent !== hqSub.textContent) s.textContent = hqSub.textContent;
    m.classList.toggle('obs-tone-live', hqMain.classList.contains('is-live'));
    m.classList.toggle('obs-tone-fault', hqMain.classList.contains('is-down'));
    s.classList.toggle('obs-tone-stale', hqSub.classList.contains('is-stale'));
  }
  if (hqMain && hqSub) {
    const mo = new MutationObserver(mirrorHqLine);
    for (const n of [hqMain, hqSub]) mo.observe(n, { childList: true, characterData: true, subtree: true, attributes: true, attributeFilter: ['class'] });
    mirrorHqLine();
  }

  // ── Applying a layout ─────────────────────────────────────────────────────
  // The view a load opens on. An ordinary load restores the view this browser
  // remembers (ss-view). A load the launcher made (`/?start=hq`, read by
  // layout.js before app.js consumes it) always opens on Overview, with the
  // Workroom showing; it does not overwrite the remembered view, so the next
  // ordinary load still returns to it. Only the first apply of the page uses
  // this; a later layout switch keeps the view in use.
  let firstApply = true;
  function openingView() {
    const launched = firstApply && layout.startedByLauncher === true;
    firstApply = false;
    if (launched) return 'overview';
    return root.getAttribute('data-view') || savedView();
  }

  function apply() {
    paintSwitches();
    applyMotion();
    cue.baseline = true;  // a layout switch replays nothing
    if (layout.current() === 'observatory') {
      moveIntoObservatory();
      buildMesh();
      setView(openingView(), { keep: true });
      // Redraw from what the page already has, saying what the latest poll
      // said: after a failed poll the old snapshot is shown as last known.
      const have = typeof state !== 'undefined' && !!state.lastSnapshot;
      if (have || lastPollOk === false) onPoll({ detail: { ok: have && lastPollOk !== false } });
    } else {
      firstApply = false;  // a load that opened in classic has used its opening
      markComms();
      markLastKnown(false);
      moveBackToClassic();
      root.removeAttribute('data-view');
    }
  }

  document.addEventListener('console:layout', apply);
  apply();
}());
