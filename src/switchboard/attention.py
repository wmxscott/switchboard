"""`@attention`: each session's status bar names the other sessions that need the user or are done.

The value is a tmux format that `status-right` shows with `#{E:@attention}`. It shows nothing in a
window with a sidebar, whose cards stand in for it. Writing it also has `__share`, in the
background, redraw each open sidebar.
"""

from __future__ import annotations

import dataclasses
import itertools
import os
import shlex
import time
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence

from switchboard import panestate as ps
from switchboard import run, tmux
from switchboard.tmux import Pane, Session

BUDGET = 60
GAP = "  "
SHOWN = (ps.NEEDS, ps.DONE)
MARK = {ps.NEEDS: "▲", ps.DONE: "✓"}
COLOUR = {ps.NEEDS: "themered", ps.DONE: "themegreen"}
HINT = ("themelightgrey", "prefix w")
SUPERSCRIPT = str.maketrans("0123456789", "⁰¹²³⁴⁵⁶⁷⁸⁹")


def refresh() -> None:
    sessions = tmux.sessions()
    if sessions:
        _write(sessions, tmux.panes())


def seen(session: str) -> None:
    """Turns `session`'s done agents idle, keeping any pending prompts, then refreshes."""
    sessions = tmux.sessions()
    if not sessions:
        return
    panes = tmux.panes()
    done = {p.id for p in panes if p.session == session and p.is_agent and p.turn == ps.DONE}
    if done:
        now = str(int(time.time()))
        run.tmux(
            *(
                command
                for pane in sorted(done)
                for command in (
                    ("set-option", "-p", "-t", pane, ps.TURN, ps.IDLE),
                    ("set-option", "-p", "-t", pane, ps.AT, now),
                )
            )
        )
        panes = [dataclasses.replace(p, turn=ps.IDLE) if p.id in done else p for p in panes]
    _write(sessions, panes)


def current_session() -> str | None:
    """The session of `$TMUX_PANE`, else of the current client; None outside tmux."""
    pane = os.environ.get("TMUX_PANE")
    if not pane and not os.environ.get("TMUX"):
        return None
    target = ("-t", pane) if pane else ()
    out = run.output("tmux", "display-message", "-p", *target, "#{session_name}")
    return (out or "").removesuffix("\n") or None


def render(states: Mapping[str, Iterable[str]], own: str) -> str:
    """`own`'s segment: the other sessions that need the user, then those that are done.

    `states` holds the displayed state of each session's agents. A session sits in the group of
    its most urgent agent and shows a mark for each shown state, with a superscript count of the
    agents in it past one: `▲²✓ name`.
    """
    counts = {name: Counter(found) for name, found in states.items() if name != own}
    names = {
        state: sorted((n for n, c in counts.items() if ps.most_urgent(c) == state), key=_order)
        for state in SHOWN
    }
    entries = [_entry(name, counts[name], state) for state in SHOWN for name in names[state]]
    if len(GAP.join("".join(text for _, text in entry) for entry in entries)) > BUDGET:
        entries = [
            [(COLOUR[state], _count(state, len(names[state])))] for state in SHOWN if names[state]
        ]
        entries.append([HINT])
    if not entries:
        return ""
    return f"{GAP.join(_style(entry) for entry in entries)}#[default] "


def unless_sidebar(segment: str) -> str:
    """`segment`, shown only where the client's window has no sidebar. Inside the conditional, a
    bare `,` or `}` would end it."""
    if not segment:
        return ""
    escaped = segment.replace(",", "#,").replace("}", "#}")
    return f"#{{?{ps.SIDEBAR_OPEN},,{escaped}}}"


def _write(sessions: Sequence[Session], panes: Sequence[Pane]) -> None:
    agents = tmux.agents_by_session(panes)
    states = {s.name: [a.state for a in agents.get(s.name, ())] for s in sessions}
    commands: list[Sequence[str]] = []
    for session in sessions:
        value = unless_sidebar(render(states, session.name))
        if value != session.attention:
            commands.append(("set-option", "-t", f"={session.name}:", tmux.ATTENTION, value))
    if any(" " in pane.sidebar for pane in panes):
        from switchboard import picker

        commands.append(("run-shell", "-b", shlex.join([*picker.command(), "__share"])))
    run.tmux(*commands)


def _entry(name: str, counts: Counter[str], group: str) -> list[tuple[str, str]]:
    marks = [(COLOUR[s], MARK[s] + superscript(counts[s])) for s in SHOWN if counts[s]]
    return [*marks, (COLOUR[group], f" {name}")]


def superscript(n: int) -> str:
    return str(n).translate(SUPERSCRIPT) if n > 1 else ""


def _style(entry: Iterable[tuple[str, str]]) -> str:
    return "".join(
        f"#[fg={colour}]" + "".join(text for _, text in parts).replace("#", "##")
        for colour, parts in itertools.groupby(entry, key=lambda part: part[0])
    )


def _count(state: str, n: int) -> str:
    if state == ps.NEEDS:
        return f"{MARK[state]} {n} {'needs' if n == 1 else 'need'} you"
    return f"{MARK[state]} {n} done"


def _order(name: str) -> tuple[str, str]:
    return name.casefold(), name
