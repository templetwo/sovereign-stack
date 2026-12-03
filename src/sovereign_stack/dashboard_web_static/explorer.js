/*
 * The chronicle explorer page (version 2 plan, step 9). Read-only.
 *
 * Every string on this page arrives from /explorer/api/*, which has already
 * decided what a browser may be sent: a lived entry is its time, layer,
 * "lived entry" and label; a protected record is its notice. This script only
 * draws what it is sent, with textContent and createElement. It builds no
 * markup from text, holds nothing between visits, and sends nothing but GETs.
 * Times are shown as the server gives them (Stack time, with the zone), never
 * from the browser's clock or zone.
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
  var state = { page: 1, size: PAGE_SIZE, query: "", filters: {} };

  function shortId(id) {
    return id.length > ID_SHOWN ? id.slice(0, ID_SHOWN) + "…" : id;
  }

  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined && text !== null) n.textContent = String(text);
    return n;
  }

  function $(id) { return document.getElementById(id); }

  function clear(node) { while (node.firstChild) node.removeChild(node.firstChild); }

  function timeText(t) {
    if (!t) return "time unknown";
    if (t.unreadable) return "unreadable stamp" + (t.stored ? " (" + t.stored + ")" : "");
    if (t.unavailable) return "Stack time unavailable (" + t.unavailable + ")";
    return t.plain + " · " + t.zone;
  }

  function asOf(t) {
    var box = $("ex-asof");
    if (!t || !t.plain) {
      box.textContent = "Stack time unavailable" + (t && t.unavailable ? ": " + t.unavailable : "");
      return;
    }
    box.textContent = "Stack time: " + t.plain + " (" + t.zone + ")";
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

  function showError(where, body, status) {
    clear(where);
    where.appendChild(el("p", "ex-error", (body && body.error) || ("request failed (" + status + ")")));
  }

  // ── The list ──────────────────────────────────────────────────────────────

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

  function load() {
    var params = Object.assign({}, state.filters, { page: state.page, size: state.size });
    var path = "/explorer/api/list";
    if (state.query) { path = "/explorer/api/search"; params.q = state.query; }
    var list = $("ex-list");
    getJSON(path + qs(params)).then(function (res) {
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

  // ── One entry ─────────────────────────────────────────────────────────────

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
    cutBox.id = "ex-cut";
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
    (body.partial_reasons || []).forEach(function (p) { box.appendChild(el("p", "ex-error", "partial read: " + p)); });
    (body.notes || []).forEach(function (n) { box.appendChild(el("p", "ex-quiet", n)); });
  }

  function drawCut(box, e) {
    var cutBox = box.querySelector("#ex-cut");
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
      if (res.status !== 200) { showError($("ex-detail"), res.body, res.status); return; }
      asOf(res.body.as_of);
      drawEntry(res.body, append);
    }, function () {
      showError($("ex-detail"), { error: "the console did not answer" }, 0);
    });
  }

  // ── The form ──────────────────────────────────────────────────────────────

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
})();
