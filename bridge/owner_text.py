"""The owner's words for the bridge's own texts (the owner-everywhere build,
2026-12-01).

The bridge's token errors, gate refusals, arrival instructions and approval
notes name the owner through the Stack's ONE reader (sovereign_stack.owner:
owner.json in the Stack's root folder, the SOVEREIGN_OWNER_* overrides,
neutral words when none is set), never through a name written here. With the
owner's own settings each text reads exactly as it read before; with none set
it names nobody.

Guarded like bridge.py's other Stack imports: if the reader cannot be
imported (a bridge with no Stack beside it), every text uses the same neutral
words the reader itself uses when no owner is set. It never raises.

TEXT ONLY. Nothing here takes part in a condition, a scope, a tier or a
status code.
"""

from __future__ import annotations

try:
    from sovereign_stack.owner import read_owner as _owner_reader
except Exception:  # noqa: BLE001 - any failure reads as "no owner set"
    _owner_reader = None


class _Neutral:
    """The reader's own neutral words, for a bridge with no Stack beside it."""

    name = None
    house = None
    pronouns = None
    subject, object, possessive = "they", "them", "their"
    reflexive = "themselves"

    @staticmethod
    def who():
        return "the owner of this Stack"

    @staticmethod
    def whose():
        return "the owner's"

    @staticmethod
    def who_of_house():
        return "the owner of this Stack"

    @staticmethod
    def house_short():
        return None

    @staticmethod
    def verb(singular, plural):
        return plural


def read_owner():
    """The owner now, from the Stack's reader; the neutral words when the
    reader cannot be imported. Never raises."""
    if _owner_reader is not None:
        try:
            return _owner_reader()
        except Exception:  # pragma: no cover - the reader never raises
            pass
    return _Neutral()


def cap(text: str) -> str:
    """First letter upper-cased, for a phrase that starts a sentence (the same
    rule as sovereign_stack.owner.cap)."""
    return text[:1].upper() + text[1:] if text else text
