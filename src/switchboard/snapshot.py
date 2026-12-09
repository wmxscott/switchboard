"""The model built once for every open sidebar to draw, kept in a file per tmux server.

`switchboard __share` builds it and pokes every sidebar, which reads it instead of building the
model again. A change to the order or the view pokes them to read the last one. Each move leaves
word of itself beside it, so that only the last of a run of quick moves pokes them. It holds no git
status, which the sidebar doesn't show, and it isn't in the user's own order, which each sidebar
applies as it reads it, so that a move made since still holds.

Only one `__share` builds at a time. One that starts while another builds leaves word for that one
to build again, and exits.
"""

from __future__ import annotations

import contextlib
import fcntl
import hashlib
import os
import pickle
import stat
import tempfile
from collections.abc import Callable
from pathlib import Path

from switchboard import __version__
from switchboard.model import Model


def folder() -> Path | None:
    """This user's own folder for it, or None when someone else could write to it."""
    base = os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir()
    where = Path(base, f"switchboard-{os.getuid()}")
    with contextlib.suppress(OSError):
        where.mkdir(mode=0o700, exist_ok=True)
    return where if _private(where) else None


def save(found: Model) -> str:
    """Writes `found` whole, for this tmux server, and gives where; "" when it can't."""
    where = _named(".model")
    if where is None:
        return ""
    try:
        with tempfile.NamedTemporaryFile(dir=where.parent, prefix=".model-", delete=False) as out:
            pickle.dump((__version__, found), out)
        os.replace(out.name, where)
    except OSError:
        return ""
    return str(where)


def saved() -> str:
    """Where `save` last wrote this tmux server's model, or "" when it hasn't."""
    where = _named(".model")
    return str(where) if where is not None and _owned(where) else ""


def load(where: str) -> Model | None:
    """The model `save` wrote at `where`, if it's still this user's own and this version's."""
    path = Path(where)
    if not where or not _private(path.parent) or not _owned(path):
        return None
    try:
        version, found = pickle.loads(path.read_bytes())
    except Exception:
        return None
    return found if version == __version__ and isinstance(found, Model) else None


def once(work: Callable[[], None]) -> None:
    """Runs `work`, unless another process is running it for this tmux server, which then runs it
    again once it's done. Either way, a run starts after this call does."""
    lock, again = _named(".lock"), _named(".again")
    try:
        if lock is None or again is None:
            raise OSError
        again.touch()
    except OSError:
        work()
        return
    while again.exists():
        with open(lock, "w") as held:
            try:
                fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                return
            while again.exists():
                again.unlink(missing_ok=True)
                work()


def mark() -> str:
    """Leaves word of a move just now on this tmux server, and gives it; "" when it can't."""
    where = _named(".moved")
    if where is None:
        return ""
    token = os.urandom(8).hex()
    try:
        where.write_text(token, encoding="utf-8")
    except OSError:
        return ""
    return token


def marked() -> str:
    """The word the last move on this tmux server left, or ""."""
    where = _named(".moved")
    try:
        return where.read_text(encoding="utf-8") if where is not None else ""
    except OSError:
        return ""


def _named(suffix: str) -> Path | None:
    from switchboard import order

    base = folder()
    if base is None:
        return None
    server = hashlib.sha256(order.server().encode()).hexdigest()[:16]
    return base / f"{server}{suffix}"


def _private(path: Path) -> bool:
    try:
        found = path.lstat()
    except OSError:
        return False
    mine = stat.S_ISDIR(found.st_mode) and found.st_uid == os.getuid()
    return mine and not found.st_mode & 0o077


def _owned(path: Path) -> bool:
    try:
        found = path.lstat()
    except OSError:
        return False
    return stat.S_ISREG(found.st_mode) and found.st_uid == os.getuid()
