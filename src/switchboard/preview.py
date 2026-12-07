"""The picker's preview of a session: its repo's group, its name and folder, its windows, and the
last lines of the pane picking the line lands on, else of its most urgent agent's pane, else of its
active pane. Two tmux calls; one that fails leaves out what it would have shown."""

from __future__ import annotations

import os
from dataclasses import dataclass

from switchboard import panestate as ps
from switchboard import picker, run, tmux
from switchboard.picker import BOLD, CURRENT, DIM, GROUP, HERE, ICON, SGR, describe, sgr
from switchboard.tmux import Pane

HEIGHT = 40
FIELDS = (
    "session_path",
    "window_index",
    "window_active",
    "pane_index",
    "pane_id",
    "pane_active",
    "pane_current_command",
    ps.ROLE,
    ps.TURN,
    ps.PENDING,
    ps.AT,
    ps.AGENT,
    "window_name",
)


@dataclass(frozen=True)
class Window:
    index: int
    name: str
    active: bool


@dataclass(frozen=True)
class Layout:
    path: str
    windows: tuple[Window, ...]
    panes: tuple[Pane, ...]
    active: Pane


def show(session: str, height: int = HEIGHT, pane: str = "", group: str = "") -> str:
    """At most `height` lines, and nothing for a header's empty session."""
    if not session:
        return ""
    lines = [*([sgr(GROUP, group)] if group else []), sgr(BOLD, session)]
    found = layout(session)
    if found:
        lines += [sgr(DIM, _home(found.path)), "", sgr(DIM, "windows")]
        lines += [_window(window, found.panes) for window in found.windows]
        picked = next((each for each in found.panes if each.id == pane), None)
        agents = [each for each in found.panes if each.is_agent]
        shown = picked or tmux.most_urgent(agents) or found.active
        last = _last(shown.id, height - len(lines) - 2)
        if last is not None:
            lines += ["", sgr(DIM, describe(shown) if shown.is_agent else _plain(shown)), *last]
    return "".join(f"{line}\n" for line in lines)


def header(folder: str, fold: str, height: int = HEIGHT) -> str:
    """A header's preview, from the picker's cached list: its group, its name, and what it holds: a
    repo's sessions and their agents, or a group's repos and theirs."""
    try:
        groups, _ = picker.cached(folder)
    except (OSError, ValueError):
        return ""
    index = int(fold) if fold.isdecimal() else len(groups)
    if index >= len(groups) or "name" not in groups[index]:
        return ""
    found = groups[index]
    held = [found] if found["rows"] else [g for g in groups if g.get("parent") == index]
    lines = [sgr(GROUP, found["group"])] if found.get("group") else []
    lines.append(sgr(BOLD if found["rows"] else GROUP, found["name"]))
    for each in held:
        lines.append("")
        if each is not found:
            lines.append(sgr(BOLD, each["name"]))
        cut = len(picker.INDENT) if "parent" in each else 0
        lines += [picker.dedent(row.split("\t", 3)[3], cut) for row in each["rows"]]
    return "".join(f"{line}\n" for line in lines[:height])


def layout(session: str) -> Layout | None:
    fmt = "\t".join(f"#{{{field}}}" for field in FIELDS)
    out = run.output("tmux", "list-panes", "-s", "-t", f"={session}", "-F", fmt)
    path, windows, panes, active = "", {}, [], None
    for line in (out or "").splitlines():
        fields = line.split("\t", len(FIELDS) - 1)
        if len(fields) != len(FIELDS) or not (fields[1].isdecimal() and fields[3].isdecimal()):
            continue
        path, window, window_on, index, pane_id, pane_on, command, *options, name = fields
        role, turn, pending, _, agent = options
        keys = ps.decode_pending(pending)
        pane = Pane(
            session, int(window), pane_id, command, role, turn, keys, agent=agent, index=int(index)
        )
        windows.setdefault(pane.window, Window(pane.window, name, window_on == "1"))
        panes.append(pane)
        if window_on == pane_on == "1":
            active = pane
    if active is None:
        return None
    return Layout(path, tuple(windows.values()), tuple(panes), active)


def _window(window: Window, panes: tuple[Pane, ...]) -> str:
    mark = sgr(CURRENT, HERE) if window.active else " "
    state = ps.most_urgent(p.state for p in panes if p.window == window.index and p.is_agent)
    icon = f" {sgr(SGR[state], ICON[state])}" if state else ""
    return f"{mark} {window.index} {window.name}{icon}"


def _last(pane: str, room: int) -> list[str] | None:
    """The pane's last `room` lines that aren't trailing blanks, reaching into its history when
    the screen's own lines run out."""
    if room < 1:
        return None
    out = run.output("tmux", "capture-pane", "-p", "-J", "-t", pane, "-S", f"-{room}")
    if out is None:
        return None
    lines = [line.rstrip() for line in out.splitlines()]
    while lines and not lines[-1]:
        lines.pop()
    return lines[-room:]


def _plain(pane: Pane) -> str:
    return f"{pane.command} · win {pane.window}"


def _home(path: str) -> str:
    home = os.path.expanduser("~").rstrip("/")
    if home and (path == home or path.startswith(f"{home}/")):
        return f"~{path[len(home) :]}"
    return path
