"""
The owner's command for the Gemini door's sign-ins (the Gemini door tidy-up of 2026-12-07).

  python -m gemini_bridge.cli list
  python -m gemini_bridge.cli revoke <family-prefix>
  python -m gemini_bridge.cli revoke-all

Modelled on clients/claude_bridge/cli.py, and like it with no confirmation
prompt: every form acts at once. Every form first prints the root folder and
the sign-in store it acts on, which are the door's own (SOVEREIGN_ROOT, else
~/.sovereign; bound when gemini_bridge.oauth is imported).

A token family is everything one sign-in produced: one refresh pass and the
access passes minted from it. On this door a refresh pass does not rotate and
each refresh moves its expiry 30 days out, so a connection that keeps
refreshing never ages out; ending a family here is how the owner ends one.

  list        one row per family: the first 12 characters of its id (what
              the door's audit calls `family`), the client's name, when it
              was issued, when last refreshed, when it expires, its status.
              Never a pass, a full family id, a client id or a file name
              (the file names are the passes).
  revoke      ends the one family whose id starts with the prefix. A prefix
              that matches none, or more than one, changes nothing.
  revoke-all  ends every family. The client registry is left as it is (the
              Claude door's revoke-all also forgets its clients; this one does
              not), so a client signs in again with the owner's tap and no new
              registration.

Ending a family is oauth.revoke_family: it FIRST writes the family's marker
(<oauth>/ended/<sha256 of the id>), which the door checks at every use, then
deletes its access passes and marks its refresh pass revoked. From the marker
on, no pass of the family is accepted and no refresh of it succeeds, even if a
refresh the server was answering at that moment writes its records back (the
door then undoes that write itself). A record that carries no family id is no
pass to the door (it refuses it, and mints none); one made by hand is still
listed, as "(none)", and ended by revoke-all.

After acting, the command reads the store again. What that now checks: every
family it ended carries its marker (a marker that could not be written is the
one way an ended family could come back), and the "(none)" group has no record
left that reads live. If either fails it says NOT DONE and exits 1.

One row per family ended is appended to the door's audit,
<root>/gemini_bridge/audit/door_calls.jsonl (event owner_revoke). That file is
the one thing outside <root>/gemini_bridge/oauth/ this command writes. If the
row cannot be written the revoke still stands and stderr says so.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from . import oauth

# CLIENT_NAME_CHARS. Set by: this build (the Gemini door tidy-up of 2026-12-07). Why: a client's name is
# whatever an unauthenticated registration sent, and the row must stay one
# line on the owner's screen. Measured from: the names Google's clients send
# are short product names. Reached: the name is cut and ends with "...".
CLIENT_NAME_CHARS = 40

_NO_FAMILY = ""


def _read_dir(directory) -> tuple[list[dict], int]:
    """(records, unreadable count). File names are never kept: they are passes."""
    records, unreadable = [], 0
    for path in sorted(directory.glob("*.json")):
        try:
            data = json.loads(path.read_text())
        except (OSError, json.JSONDecodeError, UnicodeDecodeError):
            unreadable += 1
            continue
        if isinstance(data, dict):
            records.append(data)
        else:
            unreadable += 1
    return records, unreadable


def _family_of(record: dict) -> str:
    value = record.get("family_id")
    return value if isinstance(value, str) else _NO_FAMILY


def _families() -> tuple[dict[str, dict], int]:
    families: dict[str, dict] = {}
    access, bad_a = _read_dir(oauth._TOKENS_DIR)
    refresh, bad_r = _read_dir(oauth._REFRESH_DIR)
    for rec in access:
        families.setdefault(_family_of(rec), {"access": [], "refresh": []})["access"].append(rec)
    for rec in refresh:
        families.setdefault(_family_of(rec), {"access": [], "refresh": []})["refresh"].append(rec)
    return families, bad_a + bad_r


def _status(family_id: str, fam: dict) -> str:
    if not family_id:
        return "no family (refused)"
    if oauth.family_ended(family_id):
        return "revoked"
    if fam["refresh"]:
        recs = fam["refresh"]
        if any(r.get("status") == "active" and not oauth._expired(r) for r in recs):
            return "active"
        if any(r.get("status") == "revoked" for r in recs):
            return "revoked"
        return "expired"
    if any(not oauth._expired(r) for r in fam["access"]):
        return "active (no refresh pass)"
    return "expired"


def _live(fam: dict) -> bool:
    """For the "(none)" group only: any access record at all, or a refresh
    record still marked active. (The door refuses these records anyway; the
    command still clears them.)"""
    return bool(fam["access"]) or any(r.get("status") == "active" for r in fam["refresh"])


def _zone():
    try:
        from sovereign_stack.owner import owner_timezone

        name = owner_timezone()
        if name:
            return ZoneInfo(name), name
    except Exception:  # noqa: BLE001 - an unusable zone falls back to UTC
        pass
    return timezone.utc, "UTC"


def _when(value, zone) -> str:
    if not isinstance(value, str) or not value:
        return "-"
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return "?"
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(zone).strftime("%Y-%m-%d %H:%M")


def _client_name(client_id, clients: dict) -> str:
    rec = clients.get(client_id) if isinstance(client_id, str) else None
    name = rec.get("client_name") if isinstance(rec, dict) else None
    if not isinstance(name, str) or not name:
        return "(not registered)"
    clean = "".join(c if c.isprintable() else "?" for c in name)
    if len(clean) > CLIENT_NAME_CHARS:
        clean = clean[: CLIENT_NAME_CHARS - 3] + "..."
    return clean


def _shown(family_id: str) -> str:
    return family_id[:12] if family_id else "(none)"


def _where() -> None:
    print(f"root: {oauth._GEMINI_DIR.parent}")
    print(f"store: {oauth._OAUTH_DIR}")


# A store with no sign-in record at all is said out loud: a mistyped root
# gives exactly that (importing the door's oauth module creates an empty store
# there), and "0 families ended" would otherwise read as done.
EMPTY_STORE_NOTE = (
    "this store holds no sign-ins at all. If the door has connections, this is not "
    "the door's root: check the root above against the server's SOVEREIGN_ROOT."
)


def _row(family_id: str, fam: dict, clients: dict, zone) -> list[str]:
    refresh = fam["refresh"][0] if fam["refresh"] else None
    first = refresh or min(fam["access"], key=lambda r: str(r.get("issued_at", "")))
    if refresh is not None:
        expires = refresh.get("expires_at")
        refreshed = refresh.get("last_refreshed_at")
    else:
        expires = max((str(r.get("expires_at", "")) for r in fam["access"]), default="")
        refreshed = None
    return [
        _shown(family_id),
        _client_name(first.get("client_id"), clients),
        _when(first.get("issued_at"), zone),
        _when(refreshed, zone) if refreshed else "never",
        _when(expires, zone),
        _status(family_id, fam),
    ]


def cmd_list() -> int:
    _where()
    families, unreadable = _families()
    zone, zone_name = _zone()
    clients = oauth._load_clients()
    print(f"times in {zone_name}")
    header = ["FAMILY", "CLIENT", "ISSUED", "LAST REFRESHED", "EXPIRES", "STATUS"]
    rows = [
        _row(fid, fam, clients, zone)
        for fid, fam in sorted(
            families.items(),
            key=lambda item: str((item[1]["refresh"] or item[1]["access"])[0].get("issued_at", "")),
        )
    ]
    widths = [max(len(r[i]) for r in [header, *rows]) for i in range(len(header))]
    for r in [header, *rows]:
        print("  ".join(cell.ljust(widths[i]) for i, cell in enumerate(r)).rstrip())
    print(f"{len(rows)} families")
    if not families:
        print(f"note: {EMPTY_STORE_NOTE}")
    if unreadable:
        print(f"{unreadable} files could not be read (an unreadable file opens nothing)")
    return 0


def _audit(family_id: str) -> None:
    try:
        from . import mcp_http

        mcp_http.audit_owner_revoke(family_id)
    except Exception as exc:  # noqa: BLE001 - the revoke stands without its row
        print(
            f"warning: the audit row for family {_shown(family_id)} was not written "
            f"({type(exc).__name__}); the revoke stands",
            file=sys.stderr,
        )


def _end_unfamilied() -> int:
    """End the records that carry no family id (revoke_family refuses an
    empty id). Same effect as revoke_family: access deleted, refresh marked
    revoked. Returns the count of records changed."""
    touched = 0
    for path in oauth._TOKENS_DIR.glob("*.json"):
        try:
            data = json.loads(path.read_text())
        except (OSError, json.JSONDecodeError, UnicodeDecodeError):
            continue
        if isinstance(data, dict) and _family_of(data) == _NO_FAMILY:
            path.unlink(missing_ok=True)
            touched += 1
    for path in oauth._REFRESH_DIR.glob("*.json"):
        try:
            data = json.loads(path.read_text())
        except (OSError, json.JSONDecodeError, UnicodeDecodeError):
            continue
        if (
            isinstance(data, dict)
            and _family_of(data) == _NO_FAMILY
            and data.get("status") != "revoked"
        ):
            data["status"] = "revoked"
            data["revoked_at"] = oauth._now().isoformat()
            oauth._write_secure(path, json.dumps(data, indent=2))
            touched += 1
    return touched


def _end(family_id: str) -> tuple[int, bool]:
    """(records changed, whether the family's marker was newly written). A
    family ended before markers existed gets its marker now, with no record
    left to change: that is still a change, and it is reported."""
    if not family_id:
        return _end_unfamilied(), False
    marked_before = oauth.family_ended(family_id)
    touched = oauth.revoke_family(family_id)
    return touched, (not marked_before and oauth.family_ended(family_id))


def _still_live(family_ids) -> list[str]:
    """The ended families the door could still admit: a family without its
    marker, or a "(none)" group with a record that reads live."""
    families, _ = _families()
    left = []
    for fid in family_ids:
        if fid:
            if not oauth.family_ended(fid):
                left.append(fid)
        elif fid in families and _live(families[fid]):
            left.append(fid)
    return left


def _report_still_live(left: list[str]) -> None:
    print(
        f"NOT DONE: {len(left)} ended families are not marked ended or still hold a live "
        f"record ({', '.join(_shown(f) for f in left)}): still live after the revoke. "
        "See the error above; run this again."
    )


def cmd_revoke(prefix: str) -> int:
    _where()
    if not prefix:
        print("refused: the family prefix is empty; nothing changed")
        return 2
    families, _ = _families()
    matches = sorted(fid for fid in families if fid and fid.startswith(prefix))
    if not matches:
        print(f"no family starts with {prefix[:12]!r}; nothing changed")
        return 2
    if len(matches) > 1:
        shown = ", ".join(_shown(f) for f in matches)
        print(
            f"{len(matches)} families start with {prefix[:12]!r} ({shown}); nothing changed. "
            "Give more characters."
        )
        return 2
    family_id = matches[0]
    touched, newly_marked = _end(family_id)
    if touched:
        _audit(family_id)
        print(f"revoked family {_shown(family_id)}: {touched} records ended")
    elif newly_marked:
        _audit(family_id)
        print(
            f"revoked family {_shown(family_id)}: 0 records ended "
            "(its records were already ended; it is now marked ended)"
        )
    else:
        print(f"family {_shown(family_id)} had nothing left to end; nothing changed")
    left = _still_live([family_id])
    if left:
        _report_still_live(left)
        return 1
    return 0 if (touched or newly_marked) else 1


def cmd_revoke_all() -> int:
    _where()
    families, _ = _families()
    if not families:
        print(f"nothing ended: {EMPTY_STORE_NOTE}")
        return 1
    ended_families = ended_records = 0
    for family_id in sorted(families):
        touched, newly_marked = _end(family_id)
        if touched or newly_marked:
            ended_families += 1
            ended_records += touched
            _audit(family_id)
    print(f"revoke-all: {ended_families} families ended, {ended_records} records ended")
    left = _still_live(sorted(families))
    if left:
        _report_still_live(left)
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m gemini_bridge.cli",
        description="The owner's command for the Gemini door's sign-ins.",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list", help="one row per token family")
    p_revoke = sub.add_parser("revoke", help="end the one family whose id starts with a prefix")
    p_revoke.add_argument("family_prefix", help="the start of a family id, as `list` shows it")
    sub.add_parser("revoke-all", help="end every family (the client registry is kept)")
    args = parser.parse_args(argv)

    if args.command == "list":
        return cmd_list()
    if args.command == "revoke":
        return cmd_revoke(args.family_prefix)
    if args.command == "revoke-all":
        return cmd_revoke_all()
    return 2


if __name__ == "__main__":
    sys.exit(main())
