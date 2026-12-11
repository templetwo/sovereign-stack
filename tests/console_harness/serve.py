"""Console preview harness: the console's real front end on made-up data.

    python -m tests.console_harness.serve [--port 3460] [--state healthy]
                                          [--hq demo|off] [--explorer on|off]
                                          [--now <epoch>] [--static-dir <abs folder>]

A standalone stdlib server. It serves the static files of THIS checkout's
console (src/sovereign_stack/dashboard_web_static/), read from disk on every
request as the real server does, and answers the routes the page calls with
the made-up data in fixtures.py. It is test-only and never deployed.

WHAT IT NEVER DOES, by construction:
  * It never imports dashboard_web, hq_panel or hq_push (nor anything from
    sovereign_stack): no watcher thread, no chat.db probe, no push poller, and
    no code that can spawn a terminal or a `claude` process. At exit it prints
    whether any of those modules was loaded, so a run can show it.
  * Every POST is refused with 404, /hq/start and /hq/input included, with
    one exception: /hq/resize is answered 200 as a counted no-op while the DEMO
    terminal is shown (the real server answers it 200; a refusal would make the
    page re-send it and spoil any check that counts resizes). The HQ panel's
    terminal shows a fixed DEMO text from a canned /hq/stream.
  * It binds 127.0.0.1 only, and refuses to start if the port is taken.
  * It reads nothing under any Stack root and calls no other service.

Switching the made-up state while it runs (GET, this server only):
  /__harness/state            -> the current state and the choices
  /__harness/state?set=down   -> switch (healthy|stale|down|unknown|empty|unreachable)
  /__harness/hq?running=0|1   -> the HQ panel off (Start HQ shown) or the DEMO terminal
  /__harness/hq-feed?q=cpr,da -> send terminal queries down every open DEMO /hq/stream, as
                                 a session's own output would (fixed vocabulary only:
                                 cpr = cursor position request, da = device attributes)
  /__harness/header?set=long|short -> the header text at its long or its typical length
  /__harness/explorer?set=on|off   -> the explorer switch, as the real one: off answers
                                      every /explorer route 404 "not enabled"

The clickable preview (Console V3 S8), for a person to click through:
  /__harness/                 -> an index of links: every state in both layouts and
                                 themes, the views, motion, header text, switches, sizes
  /__harness/go?state=&layout=&theme=&motion=&view=&header=&explorer=&hq=&size=
                              -> sets the harness, writes the console's own local
                                 choices (ss-*), opens the console (or a frame)
  /__harness/frame?size=WxH[&layout=]  -> the console in a frame of that size
"""

from __future__ import annotations

import argparse
import base64
import html
import json
import signal
import socket
import sys
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

if __package__ in (None, ""):  # run as a file: make `tests.console_harness` importable
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tests.console_harness import fixtures  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
STATIC_DIR = REPO / "src" / "sovereign_stack" / "dashboard_web_static"
DEFAULT_PORT = 3460
HARNESS_STATES = fixtures.STATES + ("unreachable",)
FORBIDDEN_MODULES = (
    "sovereign_stack.dashboard_web",
    "sovereign_stack.hq_panel",
    "sovereign_stack.hq_push",
    "sovereign_stack",
)

# The explorer link the real index route inserts when the explorer is on
# (dashboard_explorer.LINK before dashboard_explorer.ANCHOR). Copied, not
# imported: importing the explorer would import the Stack.
EXPLORER_LINK = (
    b'<a class="theme-toggle explorer-link" href="/explorer" title="Chronicle explorer" '
    b'aria-label="Open the chronicle explorer">&#9776;</a>\n        '
)
EXPLORER_ANCHOR = b'<button class="theme-toggle" id="aurora-toggle"'

CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
}
EXPLORER_ASSETS = {
    "/explorer": "explorer.html",
    "/explorer/": "explorer.html",
    "/explorer/explorer.js": "explorer.js",
    "/explorer/explorer.css": "explorer.css",
}


class HarnessState:
    def __init__(
        self, state: str, hq_running: bool, explorer: bool, now=None, static_dir=None, header="long"
    ):
        self.lock = threading.Lock()
        self.state = state
        self.hq_running = hq_running
        self.explorer = explorer
        self.now = now  # a fixed moment for every made-up reply, or None for the clock
        self.header = header  # 'long' or 'short' header text (fixtures.HEADER_VARIANTS)
        self.static_dir = static_dir or STATIC_DIR
        self.requests: list[str] = []  # method + path of every request, for the run log


HARNESS: HarnessState | None = None


def _read_static(name: str) -> bytes | None:
    p = HARNESS.static_dir / name
    if not p.is_file():
        return None
    try:
        return p.read_bytes()
    except OSError:
        return None


# ── The clickable preview (Console V3 S8): harness-only pages ──────────────────
# /__harness/        an index of links: every state in both layouts and both
#                    themes, the observatory's views and motion settings, the
#                    header text, the explorer and HQ switches, and the four
#                    sizes (each a frame of that size).
# /__harness/go?...  sets this harness's state, header, explorer and HQ switch,
#                    then a small page writes the console's own local choices
#                    (ss-theme, ss-motion, ss-view; the layout goes by ?layout=,
#                    which layout.js keeps) and opens the console, or the console
#                    in a frame of one of the four sizes.
# /__harness/frame?size=WxH[&layout=...]  the console in a frame of that size:
#                    the console's width rules answer to the frame's width, so
#                    this is how a phone or tablet lays it out (a desktop
#                    browser, not a phone).
# Every value is checked against a fixed list before it is used; the pages hold
# only fixed text and those checked values. Test-only, never deployed.
PREVIEW_LAYOUTS = ("observatory", "classic")
PREVIEW_THEMES = ("dark", "light")
PREVIEW_MOTIONS = ("live", "calm", "reduced")
PREVIEW_VIEWS = ("overview", "mesh", "governance", "record", "system")
PREVIEW_VIEW_NAMES = {
    "overview": "Overview",
    "mesh": "Mesh",
    "governance": "Governance",
    "record": "Chronicle",
    "system": "System",
}
PREVIEW_SIZES = ("1440x900", "1024x768", "768x1024", "390x844")
PREVIEW_CHOICES = {
    "state": HARNESS_STATES,
    "header": fixtures.HEADER_VARIANTS,
    "layout": PREVIEW_LAYOUTS,
    "theme": PREVIEW_THEMES,
    "motion": PREVIEW_MOTIONS,
    "view": PREVIEW_VIEWS,
    "size": PREVIEW_SIZES,
    "explorer": ("on", "off"),
    "hq": ("demo", "off"),
}

PREVIEW_STYLE = """
body { font: 14px/1.5 system-ui, -apple-system, sans-serif; margin: 24px; background: #191b1b; color: #f4f4ef; }
a { color: #c7b8e8; } a:focus-visible { outline: 2px solid #c7b8e8; outline-offset: 2px; }
h1 { font-size: 24px; font-weight: 500; margin: 0 0 4px; } h2 { font-size: 13px; letter-spacing: 1.2px; text-transform: uppercase; color: #a4aaa6; margin: 22px 0 6px; }
p, li { color: #d4d6d0; max-width: 72ch; } table { border-collapse: collapse; } td, th { padding: 4px 12px 4px 0; text-align: left; }
th { color: #a4aaa6; font-weight: 600; } .note { color: #a4aaa6; } code { font-size: 13px; }
iframe { border: 1px solid #353939; border-radius: 12px; background: #fff; display: block; margin-top: 12px; }
"""


def _preview_page(title: str, body: str) -> bytes:
    page = (
        "<!doctype html>\n<html lang='en'><head><meta charset='utf-8'>"
        f"<title>{html.escape(title)}</title><style>{PREVIEW_STYLE}</style></head>"
        f"<body>{body}</body></html>\n"
    )
    return page.encode("utf-8")


def _go(**kw) -> str:
    return "/__harness/go?" + urllib.parse.urlencode(kw)


def _link(href: str, text: str) -> str:
    return f'<a href="{html.escape(href)}">{html.escape(text)}</a>'


def preview_index(state: str, header: str, explorer: bool, hq_running: bool) -> bytes:
    rows = []
    for st in HARNESS_STATES:
        cells = [f"<th>{html.escape(st)}</th>"]
        for lay in PREVIEW_LAYOUTS:
            for th in PREVIEW_THEMES:
                cells.append(
                    "<td>"
                    + _link(_go(state=st, layout=lay, theme=th, view="overview"), f"{lay} · {th}")
                    + "</td>"
                )
        rows.append("<tr>" + "".join(cells) + "</tr>")
    head = (
        "<tr><th>state</th>"
        + "".join(
            f"<th>{html.escape(lay)} · {html.escape(th)}</th>"
            for lay in PREVIEW_LAYOUTS
            for th in PREVIEW_THEMES
        )
        + "</tr>"
    )
    views = " · ".join(
        _link(_go(layout="observatory", view=v), PREVIEW_VIEW_NAMES[v]) for v in PREVIEW_VIEWS
    )
    motions = " · ".join(
        _link(_go(layout="observatory", view="overview", motion=m), m.capitalize())
        for m in PREVIEW_MOTIONS
    )
    headers = " · ".join(_link(_go(header=h), h) for h in fixtures.HEADER_VARIANTS)
    sizes = " · ".join(
        _link(_go(layout=lay, size=sz), f"{lay} at {sz}")
        for sz in PREVIEW_SIZES
        for lay in PREVIEW_LAYOUTS
    )
    switches = (
        _link(_go(explorer="on"), "explorer on")
        + " · "
        + _link(_go(explorer="off"), "explorer off")
        + " · "
        + _link(_go(hq="demo"), "HQ terminal: DEMO text")
        + " · "
        + _link(_go(hq="off"), "HQ off (Start HQ shown)")
    )
    body = f"""
<h1>Console V3 preview: the observatory on made-up data</h1>
<p class="note">Everything here is DEMO data from the preview harness (tests/console_harness). It reads no Stack,
starts nothing and refuses every POST; the HQ terminal shows a fixed DEMO text. Nothing is live.</p>
<p>Now: state <b>{html.escape(state)}</b> · header text <b>{html.escape(header)}</b> ·
explorer <b>{"on" if explorer else "off"}</b> · HQ <b>{"DEMO" if hq_running else "off"}</b> ·
{_link("/", "open the console as it is")}</p>
<h2>Every state, both layouts, both themes</h2>
<table>{head}{"".join(rows)}</table>
<h2>The observatory's views (current state)</h2><p>{views}</p>
<h2>Motion (observatory)</h2><p>{motions}</p>
<p class="note">If this computer asks for reduced motion (System Settings, Accessibility, Display), the observatory
moves nothing whatever is chosen, and says so in its rail.</p>
<h2>The four sizes</h2><p>{sizes}</p>
<p class="note">Each opens the console in a frame of that size; the console's width rules answer to the frame, so this
is the phone and tablet layout as a desktop browser draws it, not a phone. The browser window can also be resized by hand.</p>
<h2>Header text</h2><p>{headers} <span class="note">(long: the longest wording the made-up data holds; short: typical)</span></p>
<h2>Switches</h2><p>{switches}</p>
<p class="note">The layout switch is also on the page itself: "⇄ classic cockpit" in the observatory's rail, "⇄ observatory"
in the classic footer. <code>?layout=classic</code> always returns to the classic layout.</p>
"""
    return _preview_page("Console V3 preview (DEMO)", body)


def preview_go(params: dict):
    """(status, body bytes, content type). Unknown keys are refused, as are values
    outside their fixed list, so nothing a link carries reaches the page unchecked."""
    unknown = sorted(set(params) - set(PREVIEW_CHOICES))
    if unknown:
        return (
            400,
            json.dumps({"error": f"unknown setting(s): {unknown}"}).encode(),
            "application/json",
        )
    for key, value in params.items():
        if value not in PREVIEW_CHOICES[key]:
            return (
                400,
                json.dumps(
                    {"error": f"{key} must be one of {list(PREVIEW_CHOICES[key])}"}
                ).encode(),
                "application/json",
            )
    with HARNESS.lock:
        if "state" in params:
            HARNESS.state = params["state"]
        if "header" in params:
            HARNESS.header = params["header"]
        if "explorer" in params:
            HARNESS.explorer = params["explorer"] == "on"
        if "hq" in params:
            HARNESS.hq_running = params["hq"] == "demo"
    store = {}
    if "theme" in params:
        store["ss-theme"] = params["theme"]
    if "motion" in params:
        store["ss-motion"] = params["motion"]
    if "view" in params:
        store["ss-view"] = params["view"]
    target = "/"
    if "layout" in params:
        target = "/?" + urllib.parse.urlencode({"layout": params["layout"]})
    if "size" in params:
        frame = {"size": params["size"]}
        if "layout" in params:
            frame["layout"] = params["layout"]
        target = "/__harness/frame?" + urllib.parse.urlencode(frame)
    script = (
        "(function(){var s="
        + json.dumps(store)
        + ";for(var k in s){try{localStorage.setItem(k,s[k]);}catch(e){}}"
        "location.replace(" + json.dumps(target) + ");})();"
    )
    body = (
        f'<p>Opening the console… <a href="{html.escape(target)}">continue</a></p>'
        f"<script>{script}</script>"
    )
    return 200, _preview_page("Console V3 preview: opening", body), "text/html; charset=utf-8"


def preview_frame(params: dict):
    size = params.get("size", "390x844")
    layout = params.get("layout")
    if (
        size not in PREVIEW_SIZES
        or (layout is not None and layout not in PREVIEW_LAYOUTS)
        or set(params) - {"size", "layout"}
    ):
        return (
            400,
            json.dumps(
                {
                    "error": f"size must be one of {list(PREVIEW_SIZES)}; layout one of {list(PREVIEW_LAYOUTS)}"
                }
            ).encode(),
            "application/json",
        )
    w, h = size.split("x")
    src = "/" + ("?" + urllib.parse.urlencode({"layout": layout}) if layout else "")
    others = " · ".join(
        _link(
            "/__harness/frame?"
            + urllib.parse.urlencode({"size": sz, **({"layout": layout} if layout else {})}),
            sz,
        )
        for sz in PREVIEW_SIZES
    )
    body = (
        f"<p>{_link('/__harness/', '← the preview index')} · sizes: {others}</p>"
        f"<p class='note'>The console at {html.escape(size)} CSS px, in a frame. DEMO data only.</p>"
        f'<iframe src="{html.escape(src)}" width="{w}" height="{h}" title="the console at {html.escape(size)}"></iframe>'
    )
    return 200, _preview_page(f"Console V3 preview at {size}", body), "text/html; charset=utf-8"


class Handler(BaseHTTPRequestHandler):
    server_version = "console-preview-harness"

    def log_message(self, fmt, *args):  # quiet; the request list is kept instead
        return

    def _json(self, code: int, payload) -> None:
        body = json.dumps(payload, indent=2).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _bytes(self, body: bytes, content_type: str) -> None:
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _note(self, method: str) -> None:
        with HARNESS.lock:
            HARNESS.requests.append(f"{method} {self.path}")

    def do_POST(self):  # noqa: N802
        self._note("POST")
        # /hq/resize is answered as the real server answers it (200) while the
        # DEMO terminal is shown, and resizes nothing: a refused resize makes the
        # page forget the size it last sent, so a check that counts resizes would
        # measure the harness instead of the layout. It is still counted.
        if urllib.parse.urlparse(self.path).path == "/hq/resize" and HARNESS.hq_running:
            self._json(200, {"status": "ok", "note": "DEMO: nothing was resized"})
            return
        self.close_connection = True
        self._json(404, {"error": "the preview harness refuses every POST; nothing runs behind it"})

    def do_GET(self):  # noqa: N802
        self._note("GET")
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        params = {k: v[-1] for k, v in urllib.parse.parse_qs(parsed.query).items()}
        with HARNESS.lock:
            state, hq_running, explorer = HARNESS.state, HARNESS.hq_running, HARNESS.explorer

        if path == "/__harness/state":
            want = params.get("set")
            if want:
                if want not in HARNESS_STATES:
                    self._json(400, {"error": f"state must be one of {list(HARNESS_STATES)}"})
                    return
                with HARNESS.lock:
                    HARNESS.state = state = want
            self._json(
                200, {"state": state, "states": list(HARNESS_STATES), "hq_running": hq_running}
            )
            return
        if path == "/__harness/header":
            want = params.get("set")
            if want:
                if want not in fixtures.HEADER_VARIANTS:
                    self._json(
                        400, {"error": f"header must be one of {list(fixtures.HEADER_VARIANTS)}"}
                    )
                    return
                with HARNESS.lock:
                    HARNESS.header = want
            self._json(200, {"header": HARNESS.header})
            return
        if path == "/__harness/explorer":
            want = params.get("set")
            if want:
                if want not in ("on", "off"):
                    self._json(400, {"error": "explorer must be on or off"})
                    return
                with HARNESS.lock:
                    HARNESS.explorer = explorer = want == "on"
            self._json(200, {"explorer": "on" if explorer else "off"})
            return
        if path in ("/__harness", "/__harness/"):
            body = preview_index(state, HARNESS.header, explorer, hq_running)
            self._bytes(body, "text/html; charset=utf-8")
            return
        if path in ("/__harness/go", "/__harness/frame"):
            code, body, kind = (preview_go if path.endswith("go") else preview_frame)(params)
            if code == 200:
                self._bytes(body, kind)
            else:
                self._json(code, json.loads(body))
            return
        if path == "/__harness/hq-feed":
            # Review round 1 follow-up (F5): terminal queries the session itself
            # could print. Only these fixed byte strings; nothing else is sent.
            names = [x for x in (params.get("q") or "").split(",") if x]
            if not names or any(n not in FEED_QUERIES for n in names):
                self._json(400, {"error": "q must name queries from " + ",".join(FEED_QUERIES)})
                return
            with FEED_LOCK:
                for n in names:
                    FEED.append(FEED_QUERIES[n])
                total = len(FEED)
            self._json(200, {"queued": names, "fed_so_far": total})
            return
        if path == "/__harness/hq":
            if "running" in params:
                with HARNESS.lock:
                    HARNESS.hq_running = hq_running = params["running"] == "1"
            self._json(200, {"hq_running": hq_running})
            return

        if path in ("/", "/index.html"):
            body = _read_static("index.html")
            if body is None:
                self._json(500, {"error": "index.html missing"})
                return
            if explorer and body.count(EXPLORER_ANCHOR) == 1:
                body = body.replace(EXPLORER_ANCHOR, EXPLORER_LINK + EXPLORER_ANCHOR, 1)
            self._bytes(body, "text/html; charset=utf-8")
            return

        if path == "/snapshot.json":
            if state == "unreachable":
                self._json(503, {"error": "DEMO: the harness is simulating an unreachable console"})
                return
            snap = fixtures.snapshot(state, HARNESS.now, HARNESS.header)
            # The made-up hq_panel follows the HQ switch, as /hq/status does
            # (before 2026-12-09 it said "running" with the switch off).
            if not hq_running and snap.get("hq_panel"):
                snap["hq_panel"] = fixtures.hq_panel_stopped(HARNESS.now)
            self._json(200, snap)
            return
        if path == "/hq/status":
            if state == "unreachable":
                self._json(503, {"error": "DEMO unreachable"})
                return
            self._json(
                200,
                fixtures.hq_status(
                    state, HARNESS.now, hq_running=hq_running, header=HARNESS.header
                ),
            )
            return
        if path == "/session":
            self._json(200, {"csrf_token": "demo-token-not-a-secret"})
            return
        if path == "/hq/stream":
            self._demo_stream(params, hq_running)
            return
        if path == "/health":
            self._json(200, {"status": "healthy", "service": "console-preview-harness"})
            return

        if path in EXPLORER_ASSETS or path.startswith("/explorer/api/"):
            if not explorer:
                self._json(404, {"error": "not enabled", "switch": "harness --explorer"})
                return
            if path in EXPLORER_ASSETS:
                name = EXPLORER_ASSETS[path]
                body = _read_static(name)
                if body is None:
                    self._json(500, {"error": f"{name} missing"})
                    return
                self._bytes(body, CONTENT_TYPES[Path(name).suffix])
                return
            if path in ("/explorer/api/list", "/explorer/api/search"):
                self._json(
                    200,
                    fixtures.explorer_list(params if path.endswith("search") else {}, HARNESS.now),
                )
                return
            if path == "/explorer/api/entry":
                answer = fixtures.explorer_entry(params, HARNESS.now)
                self._json(
                    200 if answer else 404,
                    answer or {"error": "no entry with that id in this read"},
                )
                return
            self._json(404, {"error": "not found"})
            return

        if path.startswith("/static/"):
            name = path[len("/static/") :]
            # The real server's traversal rule: one subdirectory, vendor/.
            if ".." in name or name.startswith(".") or not name:
                self._json(404, {"error": "not found"})
                return
            if "/" in name:
                head, _, tail = name.partition("/")
                if head != "vendor" or not tail or "/" in tail or tail.startswith("."):
                    self._json(404, {"error": "not found"})
                    return
            body = _read_static(name)
            if body is None:
                self._json(404, {"error": "not found"})
                return
            self._bytes(body, CONTENT_TYPES.get(Path(name).suffix, "application/octet-stream"))
            return

        self._json(404, {"error": "not found", "path": path})

    def _demo_stream(self, params: dict, hq_running: bool) -> None:
        """A canned /hq/stream: hello, one DEMO chunk (seq 1) unless the page
        already has it, then keepalives until the client goes or the server
        stops. When the DEMO terminal is off, hello says not running and the
        stream ends with `exit`, as the real one does for a stopped session."""
        try:
            after = max(0, int(params.get("after") or 0))
        except ValueError:
            after = 0
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

        def emit(event, data, seq=None):
            parts = [f"event: {event}"] if event else []
            if seq is not None:
                parts.append(f"id: {seq}")
            parts.append(f"data: {data}")
            self.wfile.write(("\n".join(parts) + "\n\n").encode("utf-8"))
            self.wfile.flush()

        try:
            emit(
                "hello", json.dumps({"after": after, "truncated_before": 0, "running": hq_running})
            )
            if not hq_running:
                emit("exit", json.dumps({"last_exit": None}))
                return
            if after < 1:
                emit(
                    None,
                    base64.b64encode(fixtures.DEMO_TERMINAL_TEXT.encode("utf-8")).decode("ascii"),
                    1,
                )
            # Queries fed after this stream opened (/__harness/hq-feed) go down
            # it as ordinary output chunks; a keepalive every 15 s as before.
            with FEED_LOCK:
                sent = len(FEED)
            idle = 0.0
            while not STOPPING.is_set():
                STOPPING.wait(0.25)
                idle += 0.25
                with FEED_LOCK:
                    new = FEED[sent:]
                    sent = len(FEED)
                for i, raw in enumerate(new):
                    emit(None, base64.b64encode(raw).decode("ascii"), 1000 + sent - len(new) + i)
                if idle >= 15:
                    idle = 0.0
                    self.wfile.write(b": keepalive\n\n")
                    self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            return


STOPPING = threading.Event()
# /__harness/hq-feed: terminal queries a session could print, by fixed name only.
FEED_QUERIES = {"cpr": b"\x1b[6n", "da": b"\x1b[c"}
FEED: list[bytes] = []
FEED_LOCK = threading.Lock()


def port_is_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        return s.connect_ex(("127.0.0.1", port)) != 0


def forbidden_loaded() -> list[str]:
    return [m for m in FORBIDDEN_MODULES if m in sys.modules]


def build(
    port: int,
    state: str,
    hq_running: bool,
    explorer: bool,
    *,
    now=None,
    static_dir=None,
    header="long",
) -> ThreadingHTTPServer:
    global HARNESS
    if port == 3435:
        raise SystemExit("refusing port 3435: that is the live console")
    if not port_is_free(port):
        raise SystemExit(f"port {port} is in use on 127.0.0.1; pick another")
    if static_dir is not None:
        static_dir = Path(static_dir)
        if not static_dir.is_absolute() or not (static_dir / "index.html").is_file():
            raise SystemExit(
                f"--static-dir must be an absolute folder holding index.html: {static_dir}"
            )
    HARNESS = HarnessState(
        state, hq_running, explorer, now=now, static_dir=static_dir, header=header
    )
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    return server


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--port", type=int, default=DEFAULT_PORT)
    p.add_argument("--state", choices=HARNESS_STATES, default="healthy")
    p.add_argument("--hq", choices=("demo", "off"), default="demo")
    p.add_argument("--explorer", choices=("on", "off"), default="on")
    p.add_argument("--now", type=float, default=None, help="a fixed epoch moment for every reply")
    p.add_argument("--header", choices=fixtures.HEADER_VARIANTS, default="long")
    p.add_argument(
        "--static-dir", default=None, help="serve these static files instead of this checkout's"
    )
    args = p.parse_args(argv)
    server = build(
        args.port,
        args.state,
        args.hq == "demo",
        args.explorer == "on",
        now=args.now,
        static_dir=args.static_dir,
        header=args.header,
    )
    host, port = server.server_address[:2]
    print(
        f"console preview harness listening on http://{host}:{port} "
        f"(state {args.state}, hq {args.hq}, explorer {args.explorer})",
        flush=True,
    )
    print(f"static files from {HARNESS.static_dir}; now {HARNESS.now or 'the clock'}", flush=True)
    print(f"forbidden modules loaded at start: {forbidden_loaded() or 'none'}", flush=True)

    # SIGTERM ends the harness as Ctrl-C does, so a stop by pid (the preview's
    # stop command, or a process started in the background, where SIGINT may be
    # ignored) still prints the exit summary below.
    def _stop(_signum, _frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, _stop)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        STOPPING.set()  # ends any open DEMO stream; serve_forever has returned
        server.server_close()
        print(f"forbidden modules loaded at exit: {forbidden_loaded() or 'none'}", flush=True)
        with HARNESS.lock:
            posts = [
                r
                for r in HARNESS.requests
                if r.startswith("POST") and not r.startswith("POST /hq/resize")
            ]
            resizes = [r for r in HARNESS.requests if r.startswith("POST /hq/resize")]
            print(f"resizes answered as no-ops: {len(resizes)}", flush=True)
            print(
                f"requests served: {len(HARNESS.requests)}; POSTs refused: {len(posts)}", flush=True
            )
            for r in posts:
                print(f"  refused {r}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
