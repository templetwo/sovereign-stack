"""Saying plainly that no author was given (version 2, October's plan Task 11).

Every path that writes to the record either carries the caller's name through,
or says in what it stores that no author was given. This module is the one
place that decides which, so every writer uses the same words.

The marker is ONE separate key, ``no_author``, added only when it applies, so
an entry whose author was named is stored exactly as before. It is never
written into ``source_instance``: the heartbeat's attribution census
(attribution.py) counts any non-empty ``source_instance`` as a name, and a
sentence there would count an unnamed entry as attributed. It is never written
into ``timestamp``, ``domain`` or ``content`` either: those three are the claim
id's preimage (provenance.derive_claim_id), so the marker cannot move an id.

Nothing is refused here. A writer that names nobody still writes; the entry
says so. A placeholder name ("unknown", "test", ...) is kept as the caller gave
it, beside the marker, so nothing the caller sent is rewritten. Whether a name
is a placeholder is handoff.is_placeholder_name, imported, never copied: one
rule says who is nobody everywhere in the house (it also catches a name that
only LOOKS like a placeholder, such as full-width letters). Using it here can
only add a marker; it never changes what a write accepts.
"""

from __future__ import annotations

from .handoff import is_placeholder_name

NO_AUTHOR_KEY = "no_author"
NO_AUTHOR_GIVEN = "no author was given"
NO_AUTHOR_NAMES_NOBODY = "the name given names nobody"


def no_author_reason(name: object) -> str | None:
    """Why an entry with this author names nobody, or None when it names someone.

    None, an empty string or whitespace: NO_AUTHOR_GIVEN. A string that
    handoff.is_placeholder_name calls a placeholder (the rule readers and
    signers are held to): NO_AUTHOR_NAMES_NOBODY. Any other string names
    someone. A value that is not a string at all is left to the
    writer as it is today (None here): no writer in the tree passes one.
    """
    if name is None:
        return NO_AUTHOR_GIVEN
    if not isinstance(name, str):
        return None
    if not name.strip():
        return NO_AUTHOR_GIVEN
    if is_placeholder_name(name):
        return NO_AUTHOR_NAMES_NOBODY
    return None


def no_author_fields(name: object) -> dict[str, str]:
    """``{"no_author": <reason>}`` when ``name`` names nobody, else ``{}``.

    Shaped for a ``**`` splat or a ``dict.update`` at the writer, so a named
    write gains no key at all.
    """
    reason = no_author_reason(name)
    return {NO_AUTHOR_KEY: reason} if reason else {}
