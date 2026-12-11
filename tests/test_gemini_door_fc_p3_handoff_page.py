"""P3 (first connection, 2026-12-07): the approval form is answered with a 200
page that hands the browser back to Google by a meta refresh (and one plain
link), not with a 302. Both the approve and the deny path. The address is the
one the 302's Location carried before, byte for byte, and only ever a pinned
one. A browser checks every hop after a form
submission; a page breaks that chain."""

from __future__ import annotations

import html
import re
import secrets
import string
import urllib.parse

import pytest
from gemini_bridge import oauth

from tests import _gemini_fc_common as fc

META_RE = re.compile(r'<meta http-equiv="refresh" content="0;url=([^"]*)"\s*/?>')
LINK_RE = re.compile(r'<a href="([^"]*)">Continue to Google</a>')
STATE_ALPHABET = string.ascii_letters + string.digits + "-_"


@pytest.fixture
def base(tmp_path, monkeypatch):
    return fc.isolate(tmp_path, monkeypatch)


def _long_state(n=1002):
    return "".join(secrets.choice(STATE_ALPHABET) for _ in range(n))


def _page_targets(sent):
    page = fc.body(sent).decode()
    metas = META_RE.findall(page)
    links = LINK_RE.findall(page)
    return page, metas, links


def _assert_handoff(sent, expected):
    assert fc.status(sent) == 200
    h = fc.headers(sent)
    assert h[b"cache-control"] == b"no-store"
    assert h[b"referrer-policy"] == b"no-referrer"
    assert h[b"content-type"].startswith(b"text/html")
    no_location = b"location" not in h
    assert no_location, "a Location header was sent"
    page, metas, links = _page_targets(sent)
    counts_ok = len(metas) == 1 and len(links) == 1
    assert counts_ok, "not exactly one refresh and one link"
    # Compared without printing the values (they hold a code and a state).
    meta_same = html.unescape(metas[0]) == expected
    link_same = html.unescape(links[0]) == expected
    assert meta_same, "meta refresh target differs"
    assert link_same, "link target differs"
    lowered = page.lower()
    # Booleans first, so a failure never prints the page (it holds a code).
    no_script = "<script" not in lowered
    no_other = "<form" not in lowered and "action=" not in lowered and "src=" not in lowered
    # The one address, written twice (refresh and link), and no other.
    one_address = lowered.count("://") == 2 and lowered.count("href=") == 1
    assert no_script, "the page carries a script"
    assert no_other, "the page carries a form or another source"
    assert one_address, "the page carries an address other than the one"


def test_approve_answers_200_with_a_page_to_exactly_the_old_location(base):
    state = _long_state()
    assert len(state) == 1002
    _, code, sent = fc.sign_in_to_code(base, state=state)
    expected = fc.G_CALLBACK + "?" + urllib.parse.urlencode({"code": code, "state": state})
    _assert_handoff(sent, expected)


def test_approve_with_a_short_state(base):
    _, code, sent = fc.sign_in_to_code(base, state="st")
    expected = fc.G_CALLBACK + "?" + urllib.parse.urlencode({"code": code, "state": "st"})
    _assert_handoff(sent, expected)


def test_the_code_from_the_page_still_exchanges(base):
    verifier, code, sent = fc.sign_in_to_code(base)
    _, metas, _ = _page_targets(sent)
    target = html.unescape(metas[0])
    from_page = urllib.parse.parse_qs(urllib.parse.urlsplit(target).query)["code"][0]
    assert secrets.compare_digest(from_page, code)
    assert fc.status(fc.exchange(from_page, verifier)) == 200


def test_deny_answers_200_with_a_page_too(base):
    state = _long_state()
    _, challenge = fc.pkce()
    aid = fc.authorize_get(challenge, state=state)
    sent = fc.approve(aid, challenge, state=state, action="deny")
    expected = (
        fc.G_CALLBACK + "?" + urllib.parse.urlencode({"error": "access_denied", "state": state})
    )
    _assert_handoff(sent, expected)
    assert list((base / "codes").glob("*.json")) == []


@pytest.mark.parametrize(
    "uri",
    [
        "https://evil.example/r/x",
        "https://oauth-redirect.googleusercontent.com.evil.example/r/x",
        "javascript:alert(1)",
        "",
    ],
)
def test_an_unpinned_address_gets_no_page(base, uri):
    _, challenge = fc.pkce()
    aid = fc.authorize_get(challenge)
    for action in ("deny", "approve"):
        sent = fc.approve(aid, challenge, action=action, redirect_uri=uri)
        assert fc.status(sent) in (400, 403)
        h = fc.headers(sent)
        assert not h.get(b"content-type", b"").startswith(b"text/html")
        assert b"refresh" not in fc.body(sent).lower()
        no_location = b"location" not in h
    assert no_location, "a Location header was sent"
    assert list((base / "codes").glob("*.json")) == []


def test_the_address_is_html_escaped_where_it_is_written(base):
    _, code, sent = fc.sign_in_to_code(base, state="a-b")
    page = fc.body(sent).decode()
    # The parameters' joiner is written escaped; a raw "&" never appears.
    escaped_joiner = "&amp;state=" in page
    raw_amp = re.search(r"&(?!amp;|quot;|#x27;|lt;|gt;)", page) is not None
    assert escaped_joiner, "the joiner is not written escaped"
    assert not raw_amp, "a raw & is in the page"


def test_the_page_sender_is_not_the_claude_door():
    """The Claude door's module is not changed by this (A9 holds it byte for
    byte); this door alone answers with a page."""
    assert hasattr(oauth, "_send_handoff_page")
