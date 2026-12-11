"""Owner's commands for the LM Studio door's key.

python -m lmstudio_bridge.cli mint     make a new key, store only its SHA-256
                                       (0600), print the key ONCE to the
                                       terminal; replaces any earlier key
python -m lmstudio_bridge.cli revoke   delete the stored hash: the door
                                       refuses every request from the next
                                       one on, no restart
python -m lmstudio_bridge.cli status   whether a hash is configured (never
                                       shows it)
"""

from __future__ import annotations

import os
import sys

from . import auth


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    cmd = args[0] if args else ""
    path = auth.key_file_path()
    if cmd == "mint":
        key, digest = auth.mint()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as fh:
            fh.write(digest + "\n")
        os.replace(tmp, path)
        print(f"hash stored at {path} (mode 600). The key, shown once:")
        print(key)
        return 0
    if cmd == "revoke":
        try:
            path.unlink()
        except FileNotFoundError:
            print("no key was configured")
            return 0
        print("revoked: the door now refuses every request")
        return 0
    if cmd == "status":
        print("configured" if auth.configured_digest() else "NOT configured (door refuses all)")
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
