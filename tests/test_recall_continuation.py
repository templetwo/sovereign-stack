"""recall_insights accepts the continuation value its own answer hands back.

Task 9 of October's plan 2, carried into version 2 by the owner's ruling R3
(built 2026-12-02). A truncated recall envelope carries
``continuation: {offset, limit}`` for the next page. Before this build the tool
did not declare ``continuation``, so passing it back was screened out as an
unknown argument (named in the envelope's warnings) and the FIRST page came
back again: a seat that did what the envelope told it read the same entries
twice and never the rest.

Every entry here is made up, written to a temporary root.
"""

from __future__ import annotations

import asyncio
import json

import pytest

from tests.test_nape_autohook import _isolated_server


@pytest.fixture
def three_entries():
    with _isolated_server("recall-continuation-test") as (srv, _root):
        for word in ("alder", "birch", "cedar"):
            asyncio.run(
                srv._dispatch_tool(
                    "record_insight",
                    {"content": f"made-up entry {word}", "domain": "continuation-test"},
                )
            )
        yield srv


def _recall(srv, arguments: dict) -> dict:
    result = asyncio.run(srv._dispatch_tool("recall_insights", arguments))
    return json.loads(result[0].text)


def _contents(envelope: dict) -> list[str]:
    return [item["content"] for item in envelope["items"]]


def test_the_handed_back_continuation_reads_the_next_page(three_entries):
    srv = three_entries
    first = _recall(srv, {"domain": "continuation-test", "limit": 1})
    assert first["truncated"] is True
    assert first["continuation"] == {"offset": 1, "limit": 1}

    second = _recall(srv, {"domain": "continuation-test", "continuation": first["continuation"]})
    assert second["offset"] == 1
    assert _contents(second) and _contents(second) != _contents(first)
    assert not [w for w in second.get("warnings") or [] if "continuation" in str(w)]

    third = _recall(srv, {"domain": "continuation-test", "continuation": second["continuation"]})
    seen = _contents(first) + _contents(second) + _contents(third)
    assert sorted(seen) == sorted(f"made-up entry {w}" for w in ("alder", "birch", "cedar"))
    assert third["truncated"] is False and third["continuation"] is None


def test_an_equal_explicit_offset_is_accepted(three_entries):
    out = _recall(
        three_entries,
        {
            "domain": "continuation-test",
            "offset": 1,
            "limit": 1,
            "continuation": {"offset": 1, "limit": 1},
        },
    )
    assert out["offset"] == 1 and out["returned"] == 1


@pytest.mark.parametrize(
    "extra", [{"offset": 0}, {"limit": 2}], ids=["offset-differs", "limit-differs"]
)
def test_a_differing_explicit_value_is_refused_and_nothing_is_read(three_entries, extra):
    with pytest.raises(ValueError, match="differs from the continuation's"):
        _recall(
            three_entries,
            {"domain": "continuation-test", "continuation": {"offset": 1, "limit": 1}, **extra},
        )


@pytest.mark.parametrize(
    "bad",
    [
        "1",
        {"offset": -1, "limit": 1},
        {"offset": True, "limit": 1},
        {"offset": 1, "limit": 0},
        {"limit": 1},
        {"offset": 1, "limit": 1, "query": "x"},
    ],
    ids=["not-an-object", "negative", "bool", "zero-limit", "no-offset", "extra-key"],
)
def test_a_malformed_continuation_is_refused(three_entries, bad):
    with pytest.raises(ValueError, match="continuation must be the"):
        _recall(three_entries, {"domain": "continuation-test", "continuation": bad})


def test_the_schema_declares_it():
    from sovereign_stack import server

    tool = next(t for t in asyncio.run(server.list_tools()) if t.name == "recall_insights")
    prop = tool.inputSchema["properties"]["continuation"]
    assert prop["type"] == "object"
    assert set(prop["properties"]) == {"offset", "limit"}
