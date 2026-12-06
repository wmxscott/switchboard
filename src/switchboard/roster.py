"""The agent view: every agent in one list, ranked by how much it needs the user, in the picker and
the sidebar. Which view shows, this or the tree, is one for the picker and every sidebar, in tmux's
global `@switchboard-view`.

The picker and each sidebar keep the view they show, and the session they were drawn for, in their
folder's `view.json`. Agent items carry the group `AGENT`, which is no repo's, so Tab folds nothing.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from switchboard import cards, picker, run, tmux
from switchboard.attention import MARK, superscript
from switchboard.picker import CURRENT, DIM, HERE, ICON, MUTED, SGR, TEXT, sgr

if TYPE_CHECKING:
    from switchboard.model import Model

TREE, AGENTS = "tree", "agents"
OPTION = "@switchboard-view"
VIEW = "view.json"
AGENT, NONE = "agent", "none"
EMPTY = "no agents"
WIDTH = 48


@dataclass(frozen=True)
class Entry:
    session: str
    pane: str
    state: str
    count: int
    label: str
    why: str
    here: bool


def entries(found: Model, current: str) -> list[Entry]:
    """Every agent in `found`, ranked, with `current`'s marked as here."""
    rows = [*(row for repo in found.repos for row in repo.rows), *found.other]
    every = tmux.ranked(agent for row in rows for agent in row.agents)
    return [
        Entry(
            a.session,
            a.id,
            a.state,
            len(a.pending),
            picker.label(a),
            cards.why(a),
            a.session == current,
        )
        for a in every
    ]


def saved(found: Iterable[Entry]) -> list[dict]:
    return [asdict(entry) for entry in found]


def loaded(found: Iterable[dict]) -> list[Entry]:
    return [Entry(**entry) for entry in found]


def chosen(value: str | None) -> str:
    """The view `value` names: anything but `agents` is the tree."""
    return AGENTS if (value or "").strip() == AGENTS else TREE


def other(view: str) -> str:
    return TREE if view == AGENTS else AGENTS


def remembered() -> str:
    return chosen(run.output("tmux", "show-options", "-gqv", OPTION))


def drawn(folder: str) -> tuple[str, str]:
    """The view `folder`'s list is in, and the session it was drawn for."""
    try:
        found = json.loads(Path(folder, VIEW).read_text(encoding="utf-8"))
        return chosen(found["view"]), str(found["current"])
    except (OSError, ValueError, KeyError, TypeError):
        return TREE, ""


def keep(folder: str, view: str, current: str) -> None:
    Path(folder, VIEW).write_text(json.dumps({"view": view, "current": current}), encoding="utf-8")


def flip(folder: str) -> str:
    """Switches `folder`'s list to the other view, and makes it the view everywhere: tmux keeps it
    for the next picker or sidebar, and every other open sidebar redraws in it."""
    view, current = drawn(folder)
    view = other(view)
    keep(folder, view, current)
    own = os.environ.get("TMUX_PANE", "")
    found = run.tmux(
        ("set-option", "-g", OPTION, view),
        ("list-panes", "-a", "-F", f"#{{pane_id}}\t#{{{tmux.SIDEBAR}}}"),
    )
    endpoints = [
        endpoint
        for pane, _, endpoint in (line.partition("\t") for line in (found or "").splitlines())
        if " " in endpoint and pane != own
    ]
    if endpoints:
        from switchboard import sidebar

        sidebar.poke(endpoints)
    return view


def lines(found: Sequence[Entry]) -> list[str]:
    """The picker's agent view: a line for each agent, with its state's dot, its session and
    label, and why."""
    if not found:
        return [_line("", "", NONE, sgr(MUTED, EMPTY))]
    width = min(WIDTH, max(len(f"{entry.session} · {entry.label}") for entry in found))
    out = []
    for entry in found:
        mark = sgr(CURRENT, HERE) if entry.here else " "
        dot = sgr(SGR[entry.state], ICON[entry.state])
        name = cards.cut([(TEXT, entry.session), (DIM, f" · {entry.label}")], width)
        space = " " * (width - min(width, len(f"{entry.session} · {entry.label}")))
        display = f"{mark} {dot} {name}{space}  {sgr(DIM, entry.why)}"
        out.append(_line(entry.session, entry.pane, AGENT, display))
    return out


def items(found: Sequence[Entry], width: int) -> list[str]:
    """The sidebar's agent view: an item for each agent across two lines, as its cards are, each
    cut to `width`."""
    if not found:
        return [_line("", "", NONE, sgr(MUTED, EMPTY))]
    out = []
    for entry in found:
        mark = MARK.get(entry.state, ICON[entry.state]) + superscript(entry.count)
        here = [(CURRENT, f" {HERE}")] if entry.here else []
        head = [(SGR[entry.state], mark), *here, (TEXT, f" {entry.session}")]
        head.append((DIM, f" · {entry.label}"))
        text = "\n".join((cards.cut(head, width), cards.cut([(DIM, f"  {entry.why}")], width)))
        out.append(_line(entry.session, entry.pane, AGENT, text))
    return out


def _line(session: str, pane: str, group: str, display: str) -> str:
    return f"{session}\t{pane}\t{group}\t{display}"
