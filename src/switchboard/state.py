"""switchboard's own state, which outlives tmux: the user's order, which `order` keeps, and folds,
which `picker` keeps, in one JSON file. A missing or invalid file means none.

1.18 and earlier kept only the order, in `order.json` beside it, which is read until the state is
first saved.
"""

from __future__ import annotations

import fcntl
import json
import os
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

VERSION = 1
NAME, EARLIER, LOCK = "state.json", "order.json", ".state.lock"

Saved = dict[str, Any]


def path(name: str = NAME) -> Path:
    base = os.environ.get("XDG_STATE_HOME") or "~/.local/state"
    return Path(base, "switchboard", name).expanduser()


def load() -> Saved:
    for name in (NAME, EARLIER):
        try:
            found = json.loads(path(name).read_text(encoding="utf-8"))
        except FileNotFoundError:
            continue
        except (OSError, ValueError):
            return {}
        return found if isinstance(found, dict) else {}
    return {}


def save(saved: Saved) -> None:
    """Whole or not at all, so that a reader never finds half of it."""
    where = path()
    where.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", dir=where.parent, prefix=".state-", delete=False
    ) as out:
        json.dump({**saved, "version": VERSION}, out, indent=1)
    os.replace(out.name, where)


def update(change: Callable[[Saved], Saved | None]) -> Saved | None:
    """Saves what `change` makes of the state, unless it makes None, and gives it. A picker and
    the sidebars may change it at the same moment: each waits its turn, so that none loses
    another's change."""
    where = path(LOCK)
    where.parent.mkdir(parents=True, exist_ok=True)
    with open(where, "w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        changed = change(load())
        if changed is not None:
            save(changed)
    return changed
