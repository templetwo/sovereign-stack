// Console layout choice (Console V3, the "observatory"), loaded in <head> before
// the page paints so there is no flash of the other layout.
//
// THE ONE DEFAULT. The present layout ("classic", the cockpit) stays the
// default through the V3 build and its reviews; the last commit of the build
// flips this one line to 'observatory', and nothing else decides it.
const CONSOLE_LAYOUT_DEFAULT = 'observatory';
//
// Who wins, in order: `?layout=classic|observatory` in the address (it is also
// remembered), then the choice remembered in this browser (localStorage
// 'ss-layout'), then the default above. So after the flip, `?layout=classic` or
// a remembered 'classic' still gives the classic layout. Nothing leaves the
// browser; nothing else is stored.
//
// window.consoleLayout.set(name) switches in place, with no reload: it sets
// <html data-layout>, remembers the choice and fires 'console:layout' on
// document. The HQ terminal is never rebuilt by a switch.
//
// window.consoleLayout.startedByLauncher is true when this page was opened as
// the launcher opens it, `/?start=hq`. It is read here, in <head>, because
// app.js removes `start` from the address once it has used it (after an
// asynchronous fetch), so a later reader could miss it. The observatory uses
// it to land on Overview, with the Workroom showing, on that load.

'use strict';

(function () {
  const LAYOUTS = ['classic', 'observatory'];
  const KEY = 'ss-layout';
  const root = document.documentElement;

  function remember(name) {
    try { localStorage.setItem(KEY, name); } catch (_) { /* storage blocked: the choice lasts this page */ }
  }

  function initial() {
    let asked = null;
    try { asked = new URLSearchParams(window.location.search).get('layout'); } catch (_) { asked = null; }
    if (LAYOUTS.includes(asked)) { remember(asked); return asked; }
    let saved = null;
    try { saved = localStorage.getItem(KEY); } catch (_) { saved = null; }
    if (LAYOUTS.includes(saved)) return saved;
    return LAYOUTS.includes(CONSOLE_LAYOUT_DEFAULT) ? CONSOLE_LAYOUT_DEFAULT : 'classic';
  }

  root.setAttribute('data-layout', initial());

  let startedByLauncher = false;
  try { startedByLauncher = new URLSearchParams(window.location.search).get('start') === 'hq'; } catch (_) { startedByLauncher = false; }

  window.consoleLayout = Object.freeze({
    DEFAULT: CONSOLE_LAYOUT_DEFAULT,
    LAYOUTS: Object.freeze(LAYOUTS.slice()),
    startedByLauncher,
    current() { return root.getAttribute('data-layout'); },
    set(name) {
      if (!LAYOUTS.includes(name) || name === root.getAttribute('data-layout')) return false;
      root.setAttribute('data-layout', name);
      remember(name);
      document.dispatchEvent(new CustomEvent('console:layout', { detail: { layout: name } }));
      return true;
    },
  });
}());
