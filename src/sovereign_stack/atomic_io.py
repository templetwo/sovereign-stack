"""
Crash-safe replacement of a file's whole content.

WHY. Several stores in the record are rewritten whole: an open-threads shard
when a thread is resolved, a handoff when it is marked consumed, the spiral
state, the self-model mirror, a pending-writes proposal when it is reviewed. The
old code did ``open(path, "w")`` (or ``Path.write_text``) on the live file, and
that call EMPTIES the file before the first byte of the new content is written.
A process that dies in that window (a crash, a kill, a power loss) leaves the
file empty or half written, and every record it held is gone.

THE FIX, in one helper so no store spells it differently:

1. the new content is written to a uniquely named temporary file in the SAME
   directory (so the final rename never crosses a filesystem);
2. it is flushed and synced to the disk;
3. it is given the mode of the file it replaces, or, for a new file, exactly
   the mode ``open(path, "w")`` would have given it (0o666 less the umask,
   applied by the kernel at creation, so no process-wide umask is touched);
4. it is swapped into place with ``os.replace``, which is one atomic step: a
   reader, or the disk after a crash, sees the old file or the new file, never
   an empty or partial one;
5. the directory is synced where the platform allows, so the rename itself
   survives a power loss.

On ANY failure before the swap (the content raising while it is written, the
disk filling, the sync or the rename failing, a KeyboardInterrupt) the original
file is untouched, the temporary file is removed, and the error is raised to the
caller unchanged. Nothing here ever reports success for a write that did not
land.

THE BYTES DO NOT CHANGE. The temporary file is opened through the builtin
``open`` with the same text mode, encoding and newline handling the old call
used (``encoding=None`` means the platform default, as a bare ``open(path, "w")``
or ``Path.write_text`` had), so the file that results is byte for byte what the
old code wrote.

A SYMLINKED TARGET is written through, as ``open(path, "w")`` wrote through it:
the temporary file is made beside the link's resolved target and replaces that,
so the link stays a link.

LEFTOVER TEMPORARY FILES. A process killed between steps 1 and 4 leaves its
temporary file behind. It is named ``.<name>.<32 hex>.tmp``: it begins with a
dot and always ends in ``.tmp``, so no reader's glob matches it (the record's
readers glob ``*.jsonl``, ``*.json``, ``*.md`` or a named pattern; the walks that
skip dotted names skip it too; the one reader that accepts a bare suffix,
the synthesis daemon's handoff scan, accepts ``.json``, ``.jsonl`` and ``""``,
never ``.tmp``). Nothing removes a leftover automatically: it holds only the
content that was being written when the process died (the original file it was
meant to replace is still whole), so it is safe to delete by hand, and it is
never read as a record.
"""

from __future__ import annotations

import contextlib
import os
import secrets
import stat
from collections.abc import Callable
from pathlib import Path
from typing import IO, Any

try:
    import fcntl
except ImportError:  # not a POSIX platform: _full_sync uses os.fsync alone
    fcntl = None

__all__ = ["TEMP_SUFFIX", "replace_file_atomically", "temp_name_for"]

# Every temporary file ends in this, and starts with ".", so no reader's glob
# can match one (see the module docstring, LEFTOVER TEMPORARY FILES).
TEMP_SUFFIX = ".tmp"

# LIMIT: bytes of randomness in a temporary file's name.
#   Set by: the crash-safe rewrites build, 2026-12-01.
#   Reason: two writers (threads or processes) replacing the same file at the
#     same moment must never pick the same temporary name; 16 random bytes
#     (128 bits, 32 hex characters) make a collision negligible.
#   Taken from: the size of a random UUID; `secrets.token_hex(16)`.
#   When reached: there is no retry. The temporary file is created with
#     O_EXCL, so a collision raises FileExistsError to the caller (loudly, with
#     the original file untouched) instead of writing over another writer's
#     temporary file.
_TOKEN_BYTES = 16

# LIMIT: the longest file name the directory accepts, when the platform cannot
# say.
#   Set by: the crash-safe rewrites build, 2026-12-01.
#   Reason: the temporary name is the original name plus 38 characters, and an
#     open-threads shard is named after its domain, which can be long. A name
#     over the limit would make a resolve that works today raise ENAMETOOLONG.
#   Taken from: NAME_MAX on macOS (APFS, HFS+) and Linux (ext4) is 255 bytes;
#     `os.pathconf(dir, "PC_NAME_MAX")` is asked first and this is the fallback.
#   When reached: the original-name part of the TEMPORARY name is shortened
#     (on a UTF-8 character boundary) until the whole temporary name fits. The
#     final file keeps its own name; only the temporary file's name is cut.
_FALLBACK_NAME_MAX = 255


def _name_max(directory: Path) -> int:
    try:
        value = os.pathconf(directory, "PC_NAME_MAX")
    except (AttributeError, OSError, ValueError):
        return _FALLBACK_NAME_MAX
    return value if isinstance(value, int) and value > 0 else _FALLBACK_NAME_MAX


def temp_name_for(target_name: str, name_max: int = _FALLBACK_NAME_MAX) -> str:
    """The temporary file name for `target_name`: ``.<name>.<hex>.tmp``, within
    `name_max` bytes. Random every call."""
    token = secrets.token_hex(_TOKEN_BYTES)
    fixed = f"..{token}{TEMP_SUFFIX}"  # the leading dot, the separating dot, the rest
    room = name_max - len(os.fsencode(fixed))
    encoded = os.fsencode(target_name)
    if len(encoded) > room:
        # Cut on a character boundary: decode ignoring a split final character.
        target_name = encoded[: max(0, room)].decode("utf-8", "ignore")
    return f".{target_name}.{token}{TEMP_SUFFIX}"


def _full_sync(fd: int) -> None:
    """Sync a descriptor to stable storage.

    On macOS a plain fsync() hands the data to the drive but does not make the
    drive write its cache, so it does not survive a power loss; F_FULLFSYNC
    does. Where F_FULLFSYNC is absent (Linux) or refused (some filesystems),
    fall back to fsync(), whose failure is raised.
    """
    full = getattr(fcntl, "F_FULLFSYNC", None) if fcntl is not None else None
    if full is not None:
        try:
            fcntl.fcntl(fd, full)
            return
        except OSError:
            pass
    os.fsync(fd)


def _sync_directory(directory: Path) -> None:
    """Sync the directory so the rename is on disk, where the platform allows.

    Called only AFTER the swap: the new content is already in place and every
    reader sees it, so a failure here is not raised (it is not a failed write;
    it only means the platform would not force the rename to disk now, which
    the filesystem does on its own shortly after). Platforms that cannot open a
    directory (Windows) skip this step.
    """
    try:
        dfd = os.open(directory, os.O_RDONLY)
    except OSError:
        return
    try:
        with contextlib.suppress(OSError):
            _full_sync(dfd)
    finally:
        os.close(dfd)


def replace_file_atomically(
    path: str | os.PathLike[str],
    content: str | bytes | Callable[[IO[Any]], object],
    *,
    encoding: str | None = None,
) -> None:
    """Replace the whole content of the file at `path`, crash-safely.

    `content` is the complete new content: a str (written in text mode with
    `encoding`, None meaning the platform default exactly as ``open(path, "w")``
    had), bytes (written in binary mode), or a callable that is handed the open
    text-mode file and writes to it (for a ``json.dump(obj, f, ...)`` call kept
    byte for byte as it was).

    The file need not exist; its directory must (as with ``open(path, "w")``).
    Raises whatever the write raised, after removing the temporary file; the
    original file is then exactly as it was.
    """
    target = Path(os.path.realpath(path))
    directory = target.parent
    tmp = directory / temp_name_for(target.name, _name_max(directory))

    # O_EXCL: never write into a file someone else made. 0o666: the kernel
    # applies the umask, giving exactly the mode a new file would have had.
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666)
    try:
        try:
            existing = os.stat(target)
        except FileNotFoundError:
            existing = None
        if existing is not None:
            os.fchmod(fd, stat.S_IMODE(existing.st_mode))
        # From here the file object owns the descriptor and closes it.
        f = open(fd, "wb") if isinstance(content, bytes) else open(fd, "w", encoding=encoding)  # noqa: SIM115
        fd = -1
        with f:
            if callable(content):
                content(f)
            else:
                f.write(content)
            f.flush()
            _full_sync(f.fileno())
        os.replace(tmp, target)
    except BaseException:
        if fd != -1:
            with contextlib.suppress(OSError):
                os.close(fd)
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise
    _sync_directory(directory)
