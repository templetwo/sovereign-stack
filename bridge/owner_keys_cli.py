#!/usr/bin/env python3
"""Local owner-key admin for the phone gate (addendum 1, section B).

    owner_keys_cli.py list
    owner_keys_cli.py revoke <key_id>

LOCAL CLI ONLY: there is deliberately no HTTP route for this. It runs against
`session_tokens.DB_PATH`, the same database the bridge uses.

`revoke` does two things, because either alone is not enough: it sets
`revoked_at` on the key (so a pass bound to it can no longer use /api/owner/*,
and the key cannot be paired again) AND revokes the pass currently bound to it
(so the stolen/lost phone's bearer stops working everywhere). An unknown key
exits non-zero and changes nothing. Never prints key bytes or tokens.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import session_tokens as st  # noqa: E402

_KEY_ID_RE = re.compile(r"^[0-9a-f]{16}$")


def cmd_list() -> int:
    rows = st.list_owner_keys()
    if not rows:
        print("no owner keys")
        return 0
    print(f"{'key_id':<18}{'token_id':<20}{'created_at':<34}revoked_at")
    for r in rows:
        print(
            f"{r['key_id']:<18}{(r['token_id'] or '-'):<20}"
            f"{(r['created_at'] or '-'):<34}{r['revoked_at'] or '-'}"
        )
    return 0


def cmd_revoke(key_id: str) -> int:
    if not _KEY_ID_RE.match(key_id):
        print(f"error: {key_id!r} is not a key id (16 lowercase hex chars)", file=sys.stderr)
        return 2
    state = st.owner_key_state(key_id)
    if state is None:
        print(f"error: unknown owner key {key_id}", file=sys.stderr)
        return 1
    key_n = st.revoke_owner_key(key_id)
    pass_n = st.revoke(token_id=state["token_id"]) if state["token_id"] else 0
    print(
        f"key {key_id}: "
        + ("revoked now" if key_n else "was already revoked")
        + f"; bound pass {state['token_id'] or '-'}: "
        + ("revoked now" if pass_n else "was already dead or gone")
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list", help="show owner keys")
    rv = sub.add_parser("revoke", help="revoke a key and the pass bound to it")
    rv.add_argument("key_id")
    args = ap.parse_args(argv)
    return cmd_list() if args.cmd == "list" else cmd_revoke(args.key_id)


if __name__ == "__main__":
    sys.exit(main())
