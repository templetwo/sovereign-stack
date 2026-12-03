"""
One write lock per record file, shared by every process that writes it.

WHY. Several programs write the record at the same moment: the Stack's
service, the bridge, the daemons, scripts. The chronicle's own lock
(``provenance.chronicle_write_lock``) is a threading lock, so it serializes the
threads of ONE process and nothing else. Measured on the code before this
module (tests/test_record_write_race.py): while one process resolved open
threads, one rewrite of the shard at a time, two others appending to the same
shard lost 22 to 40 of their 60 threads, in silence. An append that lands
between a rewrite's read and its swap goes into the old copy, and the swap
throws that copy away.

WHAT. ``record_file_lock(path)`` takes an exclusive ``fcntl.flock`` on a lock
file that belongs to that one record file, waiting at most WAIT_SECONDS for
another holder to finish. Every write path of the record takes it across its
whole read-check-write span. Readers never take it, so a reader is never
blocked: ``flock`` is advisory and only the writers ask for it.

WHY A SEPARATE LOCK FILE AND NOT THE RECORD FILE ITSELF. Whole-file rewrites
are crash-safe (atomic_io): the new content goes to a temporary file that is
swapped in with ``os.replace``, so the record file is a NEW file after every
rewrite. A lock taken on the record file would be a lock on the old file, and
the next writer would open the new one and walk straight past it. The lock
file is never replaced, never written and never removed, so every process
always locks the same file. The two work together in this order of care: the
lock decides who writes, so no write is lost; the swap decides how, so no file
is ever half written.

WHERE THE LOCK FILES LIVE. In a directory named ``.locks`` beside the store,
never inside a domain directory: a record file under a directory named
``insights`` or ``open_threads`` takes its lock in ``.locks`` at that
directory's parent (the chronicle root), because metabolism removes a domain
directory once it is empty and several readers list those directories; any
other record file takes it in ``.locks`` beside itself. The rule reads only
the record file's own path, after symlinks are resolved, so two processes that
spell the path differently still meet on the same lock. A lock file is named
``<record name>.<20 hex of a sha256 of its path under the anchor>.lock``. It
holds no bytes and is safe to delete by hand only while no Stack process runs.

DEATH OF A HOLDER. The kernel drops a ``flock`` when the last descriptor of the
process that holds it is closed, which a process that dies (a crash, a kill, a
power loss) always does. A dead holder therefore never blocks the next writer.

WHEN THE LOCK CANNOT BE TAKEN. After WAIT_SECONDS the writer stops waiting and
raises RecordLockTimeout, which names the record file, the lock file and the
wait. Nothing has been written at that point; a write is never made unlocked.

ORDER. One order, the same in every process, so no two processes can ever
wait on each other:
  1. record files' locks (shards, handoff files) in ascending order of their
     LOCK FILE's path, as a string;
  2. then at most one LEDGER's lock (``leaf=True``), always last: while it is
     held no other record lock may be taken.
A call that writes two record files takes BOTH locks before its first write,
through ``record_file_locks``, which sorts them: resolve_thread and
resolve_thread_by_id (the thread's shard and the insights shard the resolution
goes to), close_session (the reflection's and the surprise's shards).
``record_insight`` with ``supersedes=`` takes its shard, then the "replaced by"
ledger. A lock asked for out of this order raises RecordLockOrderError at once
instead of risking a wait.

THE EVENT LOOP. The wait is a blocking sleep. A coroutine on the service's
event loop must never take this lock directly: it hands the write to a worker
thread (``asyncio.to_thread``), or one stuck holder in another process would
freeze every seat on the service for the whole wait.
"""

from __future__ import annotations

import contextlib
import errno
import fcntl
import hashlib
import os
import re
import threading
import time
from collections.abc import Iterator
from pathlib import Path

from .live_store_guard import refuse_if_test_targets_live

__all__ = [
    "LOCK_DIR_NAME",
    "LedgerCutError",
    "POLL_SECONDS",
    "RecordLockOrderError",
    "RecordLockTimeout",
    "WAIT_SECONDS",
    "append_only_ledger",
    "lock_path_for",
    "record_file_lock",
    "record_file_locks",
]

LOCK_DIR_NAME = ".locks"

# Directories whose record files live one or two levels down, inside domain
# directories that are created and removed as entries come and go.
_SHARD_STORES = frozenset({"insights", "open_threads"})

# WAIT_SECONDS.
# Who set it: the write-lock build of 2026-12-02 (plan step 10).
# Why: how long a writer waits for another process to finish with the same
#   record file before it gives up and says so.
# Measured from: the longest holds seen on made-up data on the build machine
#   (an Apple-silicon Mac, internal disk, every rewrite synced with
#   F_FULLFSYNC): resolve_thread_by_id rewriting a 2,000-thread shard held its
#   lock 0.017 s at most; metabolism's archive rewriting a 5,000-entry, 2.7 MB
#   insights shard 0.019 s; record_insight into that shard 0.001 s; a handoff
#   signature against a 300-row ledger 0.0007 s. 10 s is about five hundred
#   times the longest hold. The real record was not read to size it.
# When reached: the writer raises RecordLockTimeout naming the record file, the
#   lock file and the wait; nothing is written. A holder that keeps a record
#   file for 10 s is stuck, not busy.
WAIT_SECONDS = 10.0

# POLL_SECONDS.
# Who set it: as above. Why: the sleep between two tries while another process
# holds the lock (flock has no portable timed wait). Measured from: the holds
# above are tens of milliseconds, so 5 ms adds at most a few percent to a
# contended write. When reached: the writer tries again, until WAIT_SECONDS.
POLL_SECONDS = 0.005


class RecordLockTimeout(RuntimeError):
    """The write lock of one record file could not be taken within the wait."""

    def __init__(self, record_path: Path, lock_path: Path, waited: float) -> None:
        self.record_path = Path(record_path)
        self.lock_path = Path(lock_path)
        self.waited = waited
        super().__init__(
            f"could not take the write lock for {record_path} within {WAIT_SECONDS:g}s "
            f"(waited {waited:.2f}s on {lock_path}): another process holds it. "
            "Nothing was written. A write is never made unlocked, because another "
            "process's rewrite of this file would throw it away in silence."
        )


class RecordLockOrderError(RuntimeError):
    """A record lock was asked for in an order that could deadlock."""


class LedgerCutError(RuntimeError):
    """An append-only ledger is smaller than this process last left it.

    ``ledger_path`` is the ledger that was refused."""

    def __init__(self, message: str, ledger_path: Path | None = None) -> None:
        super().__init__(message)
        self.ledger_path = ledger_path


# ── where a record file's lock lives ─────────────────────────────────────────


def _anchor_and_relative(record_path: Path) -> tuple[Path, str]:
    real = Path(os.path.realpath(os.path.abspath(record_path)))
    anchor = real.parent
    for ancestor in (real.parent, *real.parent.parents):
        if ancestor.name in _SHARD_STORES:
            anchor = ancestor.parent
            break
    return anchor, real.relative_to(anchor).as_posix()


def lock_path_for(record_path: str | os.PathLike) -> Path:
    """The lock file that belongs to ``record_path``. Pure: creates nothing."""
    anchor, relative = _anchor_and_relative(Path(record_path))
    digest = hashlib.sha256(relative.encode("utf-8")).hexdigest()[:20]
    readable = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(relative).name)[:60]
    return anchor / LOCK_DIR_NAME / f"{readable}.{digest}.lock"


# ── holding ──────────────────────────────────────────────────────────────────

_local = threading.local()


def _held() -> dict[str, list]:
    """This thread's held locks: lock path -> [fd, depth, pid, leaf]."""
    held = getattr(_local, "held", None)
    if held is None:
        held = {}
        _local.held = held
    pid = os.getpid()
    # A forked child inherits the parent's thread-local map; its entries are
    # the PARENT's holds, not this process's. Forget them: a descriptor shared
    # with the parent must never be unlocked from here.
    for key in [k for k, v in held.items() if v[2] != pid]:
        del held[key]
    return held


def _acquire(lock_path: Path, record_path: Path) -> int:
    """Open the lock file and take LOCK_EX, waiting up to WAIT_SECONDS."""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(lock_path, os.O_RDWR | os.O_CREAT | getattr(os, "O_CLOEXEC", 0), 0o644)
    started = time.monotonic()
    try:
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return fd
            except OSError as exc:
                if exc.errno not in (errno.EAGAIN, errno.EWOULDBLOCK, errno.EINTR):
                    raise
            waited = time.monotonic() - started
            if waited >= WAIT_SECONDS:
                raise RecordLockTimeout(record_path, lock_path, waited)
            time.sleep(POLL_SECONDS)
    except BaseException:
        os.close(fd)
        raise


@contextlib.contextmanager
def record_file_lock(record_path: str | os.PathLike, *, leaf: bool = False) -> Iterator[Path]:
    """Hold the write lock of one record file for the ``with`` block.

    Re-entrant within one thread for the same file. ``leaf=True`` marks a
    ledger's lock: it may be taken while one other record lock is held, and no
    other may be taken while it is held (see ORDER in the module text).
    Yields the lock file's path.
    """
    record_path = Path(record_path)
    # Before any lock file or ``.locks`` directory is made: under a test run, a
    # record file in the owner's live record is refused here, so not even an
    # empty lock file lands there.
    refuse_if_test_targets_live(record_path, store="record write lock")
    lock_path = lock_path_for(record_path)
    key = str(lock_path)
    held = _held()

    entry = held.get(key)
    if entry is not None:
        entry[1] += 1
        try:
            yield lock_path
        finally:
            entry[1] -= 1
        return

    if held:
        holding = ", ".join(sorted(held))
        if any(v[3] for v in held.values()):
            raise RecordLockOrderError(
                f"asked for the lock of {record_path} while holding a ledger's lock "
                f"({holding}); a ledger's lock is always the last one taken"
            )
        if not leaf and any(k >= key for k in held):
            raise RecordLockOrderError(
                f"asked for the lock of {record_path} ({key}) while holding {holding}; "
                "record locks are taken in ascending order of their lock file's path "
                "(use record_file_locks to take several at once)"
            )

    fd = _acquire(lock_path, record_path)
    held[key] = [fd, 1, os.getpid(), leaf]
    try:
        yield lock_path
    finally:
        del held[key]
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


@contextlib.contextmanager
def record_file_locks(*record_paths: str | os.PathLike) -> Iterator[list[Path]]:
    """Hold the write locks of several record files, all taken BEFORE the block.

    For a call that writes more than one record file: every lock it needs is
    taken first, in the one order (ascending lock-file path), so a lock that
    cannot be got raises RecordLockTimeout before anything is written, and the
    locks already taken are released. Duplicates are taken once. Yields the
    lock files' paths in the order taken.
    """
    by_lock: dict[str, Path] = {}
    for p in record_paths:
        by_lock.setdefault(str(lock_path_for(p)), Path(p))
    with contextlib.ExitStack() as stack:
        taken = [stack.enter_context(record_file_lock(by_lock[k])) for k in sorted(by_lock)]
        yield taken


# ── the ledgers' own guard ───────────────────────────────────────────────────
#
# The record's ledgers only ever grow: the "replaced by" ledger, the policy
# registry, the handoff signatures, retirements and acted-on records, the thread
# touches. Two shapes of damage still read as a clean, shorter ledger to every
# reader: a ledger cut to zero bytes, and one cut cleanly at a line boundary.
# An append on top of either buries the cut for good. So, on the WRITE path
# only, a process remembers each ledger's size as it last left it (after its own
# append, or after its last check under the lock) and refuses to append to a
# ledger that is now smaller. The read path is untouched.
#
# What it cannot see, named: a cut made before this process first wrote or
# checked the ledger (a fresh process takes the ledger as it stands); a ledger
# that is gone (it is made again by the next append, as before); a cut followed
# by growth past the remembered size before this process writes again.

_LEDGER_SIZES: dict[str, int] = {}
_LEDGER_SIZES_GUARD = threading.Lock()


def _ledger_key(path: Path) -> str:
    return os.path.realpath(os.path.abspath(path))


def _refuse_if_cut(path: Path) -> None:
    try:
        size = os.stat(path).st_size
    except FileNotFoundError:
        return
    with _LEDGER_SIZES_GUARD:
        known = _LEDGER_SIZES.get(_ledger_key(path))
    if known is None or size >= known:
        return
    if size == 0:
        shape = f"cut to zero bytes (it held {known} bytes when this process last left it)"
    else:
        shape = (
            f"shrunk from {known} to {size} bytes since this process last left it "
            "(cut at a line boundary, truncated, or replaced by an older copy)"
        )
    raise LedgerCutError(
        f"refusing to append to the append-only ledger {path}: it was {shape}. "
        "Nothing was appended. An append would hide the cut from every reader; "
        "restore the ledger from a backup or confirm the cut, then restart the "
        "process that refused.",
        ledger_path=path,
    )


def _remember_size(path: Path) -> None:
    try:
        size = os.stat(path).st_size
    except FileNotFoundError:
        return
    with _LEDGER_SIZES_GUARD:
        _LEDGER_SIZES[_ledger_key(path)] = size


@contextlib.contextmanager
def append_only_ledger(ledger_path: str | os.PathLike) -> Iterator[Path]:
    """Hold an append-only ledger's lock (a leaf) and refuse a cut ledger.

    Inside the block the caller appends. On a clean exit the size the ledger
    now has is remembered for the next check; on an exception nothing is
    remembered. Raises LedgerCutError, naming the file, before the block runs
    when the ledger is smaller than this process last left it.
    """
    path = Path(ledger_path)
    with record_file_lock(path, leaf=True) as lock_path:
        _refuse_if_cut(path)
        yield lock_path
        _remember_size(path)
