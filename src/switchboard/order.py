"""The user's own order of groups, repos, worktree rows and agents, kept in a file of its own. A
missing or invalid file, or entry, means the default order.

Each list of siblings is saved by its parent: groups by name, a group's repos (`""` for the repos in
no group) by their git common dir, a repo's rows by worktree root (`other` by session name), and a
row's agents by pane id. Pane ids belong to one tmux server, so agents are saved per server.

An item is a tuple naming what it is and where: `("group", name)`, `("repo", group, path)`,
`("row", parent, key)` or `("agent", row key, pane id)`.
"""

from __future__ import annotations

import dataclasses
import json
import os
import tempfile
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, TypeVar

from switchboard.model import Model, Repo, Row

VERSION = 1
RELATIVE_PATH = "switchboard/order.json"
OTHER = "other"

Saved = dict[str, Any]
Item = tuple[str, ...]
T = TypeVar("T")


def path() -> Path:
    base = os.environ.get("XDG_STATE_HOME") or "~/.local/state"
    return Path(base, RELATIVE_PATH).expanduser()


def load() -> Saved:
    try:
        found = json.loads(path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def save(saved: Saved) -> None:
    """Whole or not at all: a picker and a sidebar may move at the same moment."""
    where = path()
    where.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", dir=where.parent, prefix=".order-", delete=False
    ) as out:
        json.dump(saved, out, indent=1)
    os.replace(out.name, where)


def server() -> str:
    """This tmux server, from `$TMUX`: its socket and its pid."""
    socket, _, rest = os.environ.get("TMUX", "").partition(",")
    pid = rest.partition(",")[0]
    return f"{socket} {pid}" if socket and pid else ""


def row_key(row: Row) -> str:
    return row.worktree.root if row.worktree else row.session.name


def apply(found: Model, saved: Saved, where: str = "") -> Model:
    """`found` in the saved order: in each list of siblings, the saved ones first, as saved, then
    the rest as they were."""
    repos, rows = _dict(saved, "repos"), _dict(saved, "rows")
    agents = _dict(_dict(saved, "agents"), where) if where else {}
    names = _sorted(_group_names(found), _list(saved, "groups"), str)
    ordered: list[Repo] = []
    for name in [*names, ""]:
        held = [repo for repo in found.repos if _group(repo) == name]
        ordered += _sorted(held, _list(repos, name), lambda repo: repo.path)

    def rows_of(held: Sequence[Row], parent: str) -> tuple[Row, ...]:
        placed = _sorted(held, _list(rows, parent), row_key)
        return tuple(_agents(each, _list(agents, row_key(each))) for each in placed)

    return Model(
        tuple(dataclasses.replace(repo, rows=rows_of(repo.rows, repo.path)) for repo in ordered),
        rows_of(found.other, OTHER),
    )


def move(saved: Saved, found: Model, item: Item, step: int, where: str = "") -> Saved | None:
    """`saved` with `item` moved `step` places among its siblings in `found`, which is in the saved
    order already, or None when it can't move. The whole list of siblings is saved as it's shown
    after the move, keeping in their places any saved before that aren't shown."""
    siblings = _siblings(found, item)
    if siblings is None or item[-1] not in siblings:
        return None
    at = siblings.index(item[-1])
    to = at + step
    if not 0 <= to < len(siblings):
        return None
    shown = list(siblings)
    shown[at], shown[to] = shown[to], shown[at]
    result = json.loads(json.dumps({**saved, "version": VERSION}))
    kind = item[0]
    if kind == "group":
        result["groups"] = _merge(_list(saved, "groups"), shown)
    elif kind == "agent":
        result["agents"] = _agents_saved(_dict(saved, "agents"), found, where, item[1], shown)
    else:
        key = "repos" if kind == "repo" else "rows"
        lists = _dict(result, key)
        lists[item[1]] = _merge(_list(lists, item[1]), shown)
        result[key] = lists
    return result


def _siblings(found: Model, item: Item) -> list[str] | None:
    match item:
        case ("group", _):
            return _group_names(found)
        case ("repo", group, _):
            return [repo.path for repo in found.repos if _group(repo) == group]
        case ("row", parent, _):
            held = found.other if parent == OTHER else _rows(found, parent)
            return list(dict.fromkeys(row_key(row) for row in held or ()))
        case ("agent", key, _):
            every = [*(row for repo in found.repos for row in repo.rows), *found.other]
            held = next((row for row in every if row_key(row) == key), None)
            return [agent.id for agent in held.agents] if held else None
    return None


def _rows(found: Model, path: str) -> tuple[Row, ...] | None:
    return next((repo.rows for repo in found.repos if repo.path == path), None)


def _agents_saved(
    agents: dict, found: Model, where: str, key: str, shown: list[str]
) -> dict[str, dict]:
    """The agents' orders, with this server's own pruned to its live panes, and dropping any dead
    server on its socket."""
    socket = where.rpartition(" ")[0]
    live = {
        agent.id
        for rows in (*(repo.rows for repo in found.repos), found.other)
        for row in rows
        for agent in row.agents
    }
    kept = {
        name: lists
        for name, lists in agents.items()
        if name != where and name.rpartition(" ")[0] != socket
    }
    own = {
        row: [pane for pane in _list(_dict(agents, where), row) if pane in live]
        for row in _dict(agents, where)
    }
    own[key] = shown
    kept[where] = {row: panes for row, panes in own.items() if panes}
    return kept


def _merge(saved: list[str], shown: list[str]) -> list[str]:
    result = list(shown)
    for n, item in enumerate(saved):
        if item in result:
            continue
        before = next((saved[k] for k in range(n - 1, -1, -1) if saved[k] in result), None)
        result.insert(result.index(before) + 1 if before is not None else 0, item)
    return result


def _agents(row: Row, saved: list[str]) -> Row:
    if not saved:
        return row
    return dataclasses.replace(row, agents=tuple(_sorted(row.agents, saved, lambda a: a.id)))


def _group(repo: Repo) -> str:
    return repo.group.name if repo.group else ""


def _group_names(found: Model) -> list[str]:
    return list(dict.fromkeys(_group(repo) for repo in found.repos if repo.group))


def _sorted(items: Sequence[T], saved: list[str], key: Callable[[T], str]) -> list[T]:
    rank = {name: n for n, name in enumerate(saved)}
    return sorted(items, key=lambda each: rank.get(key(each), len(rank)))


def _dict(data: Any, key: str) -> dict:
    value = data.get(key) if isinstance(data, dict) else None
    return value if isinstance(value, dict) else {}


def _list(data: Any, key: str) -> list[str]:
    value = data.get(key) if isinstance(data, dict) else None
    return [each for each in value if isinstance(each, str)] if isinstance(value, list) else []
