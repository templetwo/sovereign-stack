/*
 * The chronicle explorer (version 2 plan, step 9). Read-only.
 *
 * Every string it draws arrives from /explorer/api/*, which has already
 * decided what a browser may be sent: a lived entry is its time, layer,
 * "lived entry" and label; a protected record is its notice. This script only
 * draws what it is sent, with textContent and createElement. It builds no
 * markup from text, holds nothing between visits, and sends nothing but GETs.
 * Times are shown as the server gives them (Stack time, with the zone), never
 * from the browser's clock or zone.
 *
 * One reader, two places (Console V3, step S5):
 *   * the explorer page (/explorer): its own markup is in explorer.html, and
 *     this script mounts on it as it always has;
 *   * the console page's Chronicle view (observatory layout): observatory.js
 *     calls ChronicleExplorer.build() then ChronicleExplorer.mount() on its
 *     own element, so reading the chronicle never leaves the console page and
 *     never remounts the HQ terminal.
 * On the console page this file is loaded as /static/explorer.js, which the
 * console serves whatever the explorer switch says, so that when the switch is
 * off the reader can say so: the API answers 404 "not enabled", and the reader
 * shows that the explorer is switched off. It hides and invents nothing.
 */
(function () {
  "use strict";

  // PAGE_SIZE: rows asked for per page. Set by the explorer builder,
  // 2026-12-02, equal to the server's DEFAULT_PAGE_SIZE (one screen of rows on
  // a desktop). Not measured on real entries. Reached: the coverage line says
  // how many more matched and "Next" turns on.
  var PAGE_SIZE = 50;
  // ID_SHOWN: characters of a claim id drawn in a chain link. Set by the
  // explorer builder, 2026-12-02, so a link stays one line; 12 hex characters
  // tell entries apart in any one chain (not measured on real chains).
  // Reached (always, ids are 64): the drawn id ends in "…" and the whole id is
  // in the link's title.
  var ID_SHOWN = 12;

  function shortId(id) {
    return id.length > ID_SHOWN ? id.slice(0, ID_SHOWN) + "…" : id;
  }

  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined && text !== null) n.textContent = String(text);
    return n;
  }

  function clear(node) { while (node.firstChild) node.removeChild(node.firstChild); }

  function timeText(t) {
    if (!t) return "time unknown";
    if (t.unreadable) return "unreadable stamp" + (t.stored ? " (" + t.stored + ")" : "");
    if (t.unavailable) return "Stack time unavailable (" + t.unavailable + ")";
    return t.plain + " · " + t.zone;
  }

  function getJSON(path) {
    return fetch(path, { method: "GET", credentials: "same-origin", cache: "no-store" })
      .then(function (r) {
        return r.json().then(function (body) { return { status: r.status, body: body }; },
          function () { return { status: r.status, body: { error: "the reply was not JSON" } }; });
      });
  }

  function qs(obj) {
    var parts = [];
    Object.keys(obj).forEach(function (k) {
      if (obj[k] !== "" && obj[k] !== null && obj[k] !== undefined) {
        parts.push(encodeURIComponent(k) + "=" + encodeURIComponent(obj[k]));
      }
    });
    return parts.length ? "?" + parts.join("&") : "";
  }

  // The server's own answer when the explorer switch is off: 404 with the
  // error "not enabled" (dashboard_explorer.handle). Only that answer means
  // "switched off"; any other 404 is an ordinary error.
  function switchedOff(res) {
    return res.status === 404 && res.body && res.body.error === "not enabled";
  }

  function coverageText(c, order) {
    if (!c) return "—";
    var first = c.returned ? (c.page - 1) * c.size + 1 : 0;
    var last = (c.page - 1) * c.size + c.returned;
    var s = c.total_matched + " matched · showing " + first + "–" + last;
    if (order) s += " · " + (order === "relevance" ? "by relevance" : "newest first");
    if (c.truncated) {
      s += " · page size " + c.size + " reached: " + (c.total_matched - last) + " more on later pages (Next)";
    }
    var other = (c.partial_reasons || []).filter(function (r) { return r.indexOf("truncated:") !== 0; });
    if (other.length) s += " · partial: " + other.join(", ");
    return s;
  }

  // ── The reader, on any root that holds its parts ──────────────────────────
  // `opts.prefix` is put before every part's id: "" on the explorer page
  // (explorer.html's own ids), "obs-" in the console, whose page has its own
  // ids and must not take these bare. Two console-only options, so the
  // explorer page behaves exactly as before: `opts.sayOff` turns the server's
  // "not enabled" answer into a plain "switched off" line (the page itself is
  // not served at all while the switch is off); `opts.revealOnOpen` brings
  // an opened entry into view, since a narrow reader shows one pane at a time.
  function mount(root, opts) {
    opts = opts || {};
    var prefix = opts.prefix || "";
    var state = { page: 1, size: PAGE_SIZE, query: "", filters: {}, off: false };

    function $(id) { return root.querySelector("#" + prefix + id); }

    function asOf(t) {
      var box = $("ex-asof");
      if (!box) return;
      if (!t || !t.plain) {
        box.textContent = "Stack time unavailable" + (t && t.unavailable ? ": " + t.unavailable : "");
        return;
      }
      // This is the moment the server ANSWERED this search, not a running
      // clock; the header carries the live one. Said plainly so a reader
      // never takes it for "now" (it looked frozen beside the header clock).
      box.textContent = "Results read at Stack time: " + t.plain + " (" + t.zone + ")";
    }

    function showError(where, body, status) {
      clear(where);
      where.appendChild(el("p", "ex-error", (body && body.error) || ("request failed (" + status + ")")));
    }

    function showOff(body) {
      state.off = true;
      root.setAttribute("data-explorer-off", "1");
      var list = $("ex-list");
      clear(list);
      list.appendChild(el("li", "ex-off",
        "The chronicle explorer is switched off on this console" +
        (body && body.switch ? " (its switch: " + body.switch + ")" : "") +
        ", so the server sends no entries. Nothing here is hidden or made up."));
      $("ex-coverage").textContent = "explorer switched off";
      var detail = $("ex-detail");
      clear(detail);
      detail.appendChild(el("p", "ex-empty", "Nothing to open while the explorer is switched off."));
      $("p-where").textContent = "—";
      $("p-prev").disabled = true;
      $("p-next").disabled = true;
    }

    // ── The list ────────────────────────────────────────────────────────────

    function rowNode(r) {
      var li = el("li", "ex-row ex-kind-" + r.kind.replace(/[^a-z]/g, ""));
      var head = el("div", "ex-row-head");
      head.appendChild(el("span", "ex-time", timeText(r.time)));
      if (r.layer) head.appendChild(el("span", "ex-layer", r.layer));
      if (r.label) head.appendChild(el("span", "ex-label", r.label));
      li.appendChild(head);
      if (r.kind === "entry") {
        if (r.seat) head.appendChild(el("span", "ex-seat", r.seat));
        if (r.replaced) head.appendChild(el("span", "ex-badge", "replaced"));
        if (r.retired) head.appendChild(el("span", "ex-badge", "retired"));
        if (r.redacted) head.appendChild(el("span", "ex-badge", "redacted"));
        var line = el("button", "ex-first", (r.first_line || "(no text)") + (r.first_line_cut ? " …" : ""));
        line.type = "button";
        line.addEventListener("click", function () { openEntry(r.id, 0, false); });
        li.appendChild(line);
      } else {
        li.appendChild(el("div", "ex-notice", r.notice));
      }
      return li;
    }

    function load() {
      var params = Object.assign({}, state.filters, { page: state.page, size: state.size });
      var path = "/explorer/api/list";
      if (state.query) { path = "/explorer/api/search"; params.q = state.query; }
      var list = $("ex-list");
      getJSON(path + qs(params)).then(function (res) {
        if (opts.sayOff && switchedOff(res)) { showOff(res.body); return; }
        state.off = false;
        root.removeAttribute("data-explorer-off");
        if (res.status !== 200) {
          showError(list, res.body, res.status);
          $("ex-coverage").textContent = "—";
          return;
        }
        asOf(res.body.as_of);
        clear(list);
        res.body.rows.forEach(function (r) { list.appendChild(rowNode(r)); });
        var c = res.body.coverage;
        var cov = $("ex-coverage");
        clear(cov);
        cov.appendChild(el("div", "ex-cov-line", coverageText(c, res.body.order)));
        (c.notes || []).forEach(function (n) { cov.appendChild(el("div", "ex-cov-note", n)); });
        $("p-where").textContent = "page " + c.page;
        $("p-prev").disabled = c.page <= 1;
        $("p-next").disabled = !c.next_page;
      }, function () {
        showError(list, { error: "the console did not answer" }, 0);
      });
    }

    // ── One entry ───────────────────────────────────────────────────────────

    function linkNode(x) {
      var li = el("li", "ex-link");
      if (x.kind === "entry") {
        var b = el("button", "ex-first", timeText(x.time) + " · " + (x.label || "") + " · " + shortId(x.id));
        b.title = "claim id " + x.id;
        b.type = "button";
        b.addEventListener("click", function () { openEntry(x.id, 0, false); });
        li.appendChild(b);
      } else if (x.kind === "retired") {
        li.textContent = "retired, with no successor";
      } else if (x.kind === "not found") {
        li.textContent = "not in this read: " + shortId(x.id);
        li.title = "claim id " + x.id;
      } else {
        li.textContent = timeText(x.time) + " · " + (x.label || "") + " · " + x.notice;
      }
      return li;
    }

    function field(dl, name, value) {
      if (value === null || value === undefined || value === "") return;
      dl.appendChild(el("dt", null, name));
      dl.appendChild(el("dd", null, value));
    }

    function drawEntry(body, append) {
      var box = $("ex-detail");
      var e = body.entry;
      if (opts.revealOnOpen) box.setAttribute("data-open", "1");  // the console's narrow reader shows it
      if (append && e.kind === "entry") {
        var pre = box.querySelector("pre.ex-text");
        if (pre) {
          pre.appendChild(document.createTextNode(e.content));
          drawCut(box, e);
          return;
        }
      }
      clear(box);
      var dl = el("dl", "ex-fields");
      field(dl, "Time", timeText(e.time));
      field(dl, "Layer", e.layer);
      field(dl, "Label", e.label);
      if (e.kind !== "entry") {
        box.appendChild(dl);
        box.appendChild(el("p", "ex-notice", e.notice));
        return;
      }
      field(dl, "Seat", e.seat);
      field(dl, "Vantage", e.vantage);
      field(dl, "Intensity", e.intensity);
      field(dl, "Claim id", e.id);
      box.appendChild(dl);
      if (e.redacted) {
        box.appendChild(el("p", "ex-quiet",
          "Credential-shaped text in this entry was replaced before it was sent; the stored entry is unchanged."));
      }
      box.appendChild(el("pre", "ex-text", e.content));
      var cutBox = el("div", "ex-cut");
      cutBox.id = prefix + "ex-cut";
      box.appendChild(cutBox);
      drawCut(box, e);

      box.appendChild(el("h3", null, "Receipts"));
      if (!e.receipts.length) box.appendChild(el("p", "ex-quiet", "none"));
      var rl = el("ul", "ex-receipts");
      e.receipts.forEach(function (r) {
        var line = [r.status, r.kind, r.ref].filter(Boolean).join(" · ");
        var li = el("li", null, line);
        if (r.note) li.appendChild(el("div", "ex-quiet", r.note));
        rl.appendChild(li);
      });
      box.appendChild(rl);

      var ch = e.chain;
      box.appendChild(el("h3", null, "Chain"));
      box.appendChild(el("div", "ex-quiet", "Replaced:"));
      var ul = el("ul", "ex-links");
      if (!ch.replaced.length) ul.appendChild(el("li", "ex-quiet", "nothing"));
      ch.replaced.forEach(function (x) { ul.appendChild(linkNode(x)); });
      box.appendChild(ul);
      if (ch.replaced_summary) box.appendChild(el("p", "ex-quiet", ch.replaced_summary));
      box.appendChild(el("div", "ex-quiet", "Replaced by:"));
      var ul2 = el("ul", "ex-links");
      ul2.appendChild(ch.replaced_by ? linkNode(ch.replaced_by) : el("li", "ex-quiet", "nothing; current"));
      box.appendChild(ul2);
      if (ch.carry_forward) box.appendChild(el("p", "ex-quiet", ch.carry_forward));
      // "partial read" is a coverage note, not a failed request: its own class
      // (explorer.css has no rule for it, so this page draws it as before).
      (body.partial_reasons || []).forEach(function (p) { box.appendChild(el("p", "ex-error ex-partial", "partial read: " + p)); });
      (body.notes || []).forEach(function (n) { box.appendChild(el("p", "ex-quiet", n)); });
    }

    function drawCut(box, e) {
      var cutBox = box.querySelector("#" + prefix + "ex-cut");
      if (!cutBox) return;
      clear(cutBox);
      if (!e.cut) return;
      var shown = e.cut.sent_to;
      cutBox.appendChild(el("p", "ex-quiet",
        "Cut: " + shown + " of " + e.cut.total_chars + " characters shown, in parts of " + e.cut.part_chars + "."));
      if (e.cut.next_from !== null) {
        var more = el("button", "ex-btn", "Show the next part");
        more.type = "button";
        more.addEventListener("click", function () { openEntry(e.id, e.cut.next_from, true); });
        cutBox.appendChild(more);
      }
    }

    function openEntry(id, from, append) {
      getJSON("/explorer/api/entry" + qs({ id: id, from: from || "" })).then(function (res) {
        if (opts.sayOff && switchedOff(res)) { showOff(res.body); return; }
        if (res.status !== 200) { showError($("ex-detail"), res.body, res.status); return; }
        asOf(res.body.as_of);
        drawEntry(res.body, append);
        if (opts.revealOnOpen && !append) {
          var box = $("ex-detail");
          if (box && box.scrollIntoView) box.scrollIntoView({ block: "nearest" });
        }
      }, function () {
        showError($("ex-detail"), { error: "the console did not answer" }, 0);
      });
    }

    // ── The form ────────────────────────────────────────────────────────────

    function readForm() {
      state.query = $("f-q").value.trim();
      state.filters = {
        domain: $("f-domain").value.trim(),
        layer: $("f-layer").value,
        seat: $("f-seat").value.trim(),
        from: $("f-from").value,
        to: $("f-to").value,
      };
      state.page = 1;
    }

    $("ex-filters").addEventListener("submit", function (ev) {
      ev.preventDefault();
      readForm();
      load();
    });
    $("f-clear").addEventListener("click", function () {
      ["f-q", "f-domain", "f-seat", "f-from", "f-to"].forEach(function (id) { $(id).value = ""; });
      $("f-layer").value = "";
      readForm();
      load();
    });
    $("p-prev").addEventListener("click", function () { if (state.page > 1) { state.page -= 1; load(); } });
    $("p-next").addEventListener("click", function () { state.page += 1; load(); });

    readForm();
    load();
    return { reload: load };
  }

  // ── The reader's parts, built for the console page ────────────────────────
  // The same parts explorer.html holds (form, coverage, list, pager, opened
  // entry), made with createElement, every id given `prefix`. The explorer
  // page does not use this: its parts are in its own HTML.
  function build(root, prefix) {
    prefix = prefix || "";
    function withId(node, id) { node.id = prefix + id; return node; }
    function input(id, type, placeholder) {
      var i = withId(el("input"), id);
      i.type = type;
      if (placeholder) i.placeholder = placeholder;
      i.spellcheck = false;
      i.autocomplete = "off";
      return i;
    }
    function labelled(text, control) {
      var l = el("label", null, text + " ");
      l.appendChild(control);
      return l;
    }
    var top = el("div", "ex-reader-top");
    top.appendChild(withId(el("div", "ex-asof", "Results read at Stack time: —"), "ex-asof"));
    top.lastChild.setAttribute("role", "status");
    top.lastChild.setAttribute("aria-live", "polite");

    var form = withId(el("form", "ex-filters"), "ex-filters");
    form.setAttribute("autocomplete", "off");
    form.appendChild(labelled("Words", input("f-q", "search", "search by words")));
    form.appendChild(labelled("Label", input("f-domain", "text", "any tag")));
    var layer = withId(el("select"), "f-layer");
    [["", "any"], ["ground_truth", "ground_truth"], ["hypothesis", "hypothesis"], ["open_thread", "open_thread"]]
      .forEach(function (o) { var opt = el("option", null, o[1]); opt.value = o[0]; layer.appendChild(opt); });
    form.appendChild(labelled("Layer", layer));
    form.appendChild(labelled("Seat", input("f-seat", "text", "exact seat")));
    form.appendChild(labelled("From", input("f-from", "date")));
    form.appendChild(labelled("To", input("f-to", "date")));
    var go = withId(el("button", "ex-btn", "Show"), "f-go");
    go.type = "submit";
    var clr = withId(el("button", "ex-btn ex-btn-quiet", "Clear"), "f-clear");
    clr.type = "button";
    form.appendChild(go);
    form.appendChild(clr);

    var hint = el("p", "ex-hint",
      "Dates without a time are the owner's local days. Lived entries and protected records are matched only on what they show: time, layer and label.");

    var main = el("div", "ex-main");
    var listCol = el("section", "ex-list-col");
    listCol.setAttribute("aria-label", "Entries");
    listCol.appendChild(withId(el("div", "ex-coverage", "—"), "ex-coverage"));
    listCol.appendChild(withId(el("ol", "ex-list"), "ex-list"));
    var pager = el("div", "ex-pager");
    var prev = withId(el("button", "ex-btn", "Previous"), "p-prev");
    prev.type = "button";
    prev.disabled = true;
    var next = withId(el("button", "ex-btn", "Next"), "p-next");
    next.type = "button";
    next.disabled = true;
    pager.appendChild(prev);
    pager.appendChild(withId(el("span", null, "—"), "p-where"));
    pager.appendChild(next);
    listCol.appendChild(pager);
    var detail = withId(el("section", "ex-detail"), "ex-detail");
    detail.setAttribute("aria-label", "Opened entry");
    detail.setAttribute("aria-live", "polite");
    detail.appendChild(el("p", "ex-empty", "Open an entry to read it whole."));
    main.appendChild(listCol);
    main.appendChild(detail);

    root.appendChild(top);
    root.appendChild(form);
    root.appendChild(hint);
    root.appendChild(main);
    return root;
  }

  window.ChronicleExplorer = Object.freeze({ mount: mount, build: build });

  // The explorer page: its own parts are already in its HTML, at their bare
  // ids, inside .ex-shell. On the console page they are not (observatory.js
  // builds and mounts its own, with a prefix, when its Chronicle view opens).
  var page = document.getElementById("ex-filters");
  if (page) mount(page.closest(".ex-shell") || document);
})();
