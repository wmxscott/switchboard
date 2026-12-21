"""The sidebar: the picker's list, compact and long-lived, in a pane of its own, with a card under
it for each agent elsewhere that needs the user or is done. Enter switches the client viewing it,
and the sidebar stays. Its items end with a NUL (`--read0`), so that a card can span two lines.

Its fzf listens on a local port, which it records with its API key in its pane's
`@switchboard-sidebar`. `refresh` finds them there, in the pane read it already makes, and has
`__share` build the model once and ask each sidebar to reload from it: first those a client views,
then, a moment later, the rest. `--toggle` finds a window's sidebar by the same option, which
it sets to `starting` on a pane it opens until fzf records its port. It keeps the window's layout
from before in `@switchboard-layout`, to put back when it closes the sidebar.

Each list it gives fzf, it also writes to its folder by who each item is, with where in it the
cursor goes from each row of the list fzf shows. fzf's load binding moves the cursor there, so that
a redraw never moves it off its item.

fzf's colours are fixed when it starts, and some come from outside it, such as a wrapper that picks
them by the system's mode. So fzf starts with the theme it was drawn in, in
`$SWITCHBOARD_SIDEBAR_THEME`, and a poke's redraw that finds another asks it to become `__restart`.
That leaves the cursor's item as the list fzf shows and starts fzf again with the same folder: its
folds stay, and the cursor lands on the same item.

The sidebar's Python becomes fzf once it has drawn the first list, so that each sidebar costs only
its fzf while it waits. Ctrl-C, which ends it, first runs `__done`, which drops its pane's tag and
hook and removes its folder.

A layout that `select-layout` gives a window also takes in its sidebar. Each sidebar, as it starts,
sets a global hook for that, in switchboard's slot. When a layout moves or resizes a sidebar, the
hook breaks it out into a window of its own, lays out the rest again, and joins it back down the
left edge, all in tmux, with its fzf running. It joins before the window's first other pane, so
that it's first in the window's pane numbers too, as it is when it opens. tmux has no hook after
`next-layout` or `previous-layout`, but `select-layout -n` and `-p` do the same and have this one.

A window that grows or shrinks scales its panes, sidebars too. A session made detached is 80 columns
wide until a client attaches, so its pinned sidebar would grow with it. Each sidebar also sets a
global hook for a window's resize, which gives its sidebar back its width.

fzf's cursor band can't hide while its pane has no focus, so a hook on the pane, as the focus
leaves it, parks the cursor on the current session's row, which wears the same band.
"""

from __future__ import annotations

import contextlib
import dataclasses
import json
import os
import shlex
import shutil
import socket
import subprocess
import tempfile
import time
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import TYPE_CHECKING

from switchboard import cards, picker, roster, run, snapshot, theme, tmux

if TYPE_CHECKING:
    from switchboard.model import Model

FOLDER = "SWITCHBOARD_SIDEBAR"
LAUNCHED = theme.LAUNCHED
SKIP = (cards.GAP, picker.RULE)
HELD = picker.HELD
HOST = "127.0.0.1"
TIMEOUT = 0.2
COLUMNS = 32
STARTING = "starting"
LAYOUT = "@switchboard-layout"
PINNED, HIDDEN, ON = "@switchboard-pinned", "@switchboard-sidebar-hidden", "on"
LATER = 0.15
SETTLE = 0.3
CARDS = "cards.json"
INPUT = "input"
SHOWN, NEXT, MOVES, VIEWERS = "shown.json", "next.json", "moves", "viewers.json"
MOVED = "moved"
# Once a list lands, it's the one fzf shows, and the cursor, which fzf left on its row, goes to that
# row's item in it. A search's rows aren't ours to know.
LAND = (
    f'd=${FOLDER}; mv "$d/{NEXT}" "$d/{SHOWN}" 2>/dev/null && '
    '{ [ "$FZF_INPUT_STATE" = enabled ] && [ -n "$FZF_QUERY" ] || '
    f"""awk -v n="$FZF_POS" 'NR == n' "$d/{MOVES}"; }}"""
)
HEAD, ROW, CARD, MORE, TOP = "head", "row", "card", "more", "top"
AGENT, NONE = roster.AGENT, roster.NONE
LISTED = (HEAD, ROW, picker.RULE)
EDGE = picker.EDGE
BLUR = "pane-focus-out"
# switchboard's slot in tmux's hook arrays.
SLOT = 70
KEEPS = f"after-select-layout[{SLOT}]"
HOLDS = f"window-resized[{SLOT}]"
SIDEBARS = f"#{{P:#{{?#{{{tmux.SIDEBAR}}},#{{pane_id}},}}}}"
# The first pane by number that isn't a sidebar.
FIRST = f"#{{s/ .*//:#{{P:#{{?#{{{tmux.SIDEBAR}}},,#{{pane_id}} }}}}}}"
MISPLACED = (
    f"#{{P:#{{?#{{{tmux.SIDEBAR}}},#{{?#{{&&:#{{pane_at_left}},#{{&&:#{{pane_at_top}},"
    f"#{{&&:#{{pane_at_bottom}},#{{==:#{{pane_width}},{COLUMNS}}}}}}}}},,1}},}}}}"
)
RESIZED = f"#{{P:#{{?#{{&&:#{{{tmux.SIDEBAR}}},#{{!=:#{{pane_width}},{COLUMNS}}}}},1,}}}}"


def show() -> int:
    pane = os.environ.get("TMUX_PANE")
    if not pane or not os.environ.get("TMUX"):
        raise picker.PickerError("the sidebar only runs inside tmux")
    problem = picker.fzf_problem("the sidebar")
    if problem:
        raise picker.PickerError(problem)
    # It outlives worktrees, and every `sh` it starts in a removed one says its folder is gone.
    os.chdir(Path.home())
    from switchboard import attention

    folder = tempfile.mkdtemp(prefix="switchboard-")
    # As though fzf showed only the current session's row, so that the first list keeps the cursor
    # on it.
    current = attention.current_session() or ""
    Path(folder, SHOWN).write_text(json.dumps([(ROW, current)]), encoding="utf-8")
    # A pinned window's hook opens it with no tag, and tmux-resurrect types it into a shell.
    run.tmux(
        ("set-option", "-p", "-o", "-q", "-t", pane, tmux.SIDEBAR, STARTING),
        (
            "set-hook",
            "-p",
            "-t",
            pane,
            BLUR,
            f"run-shell -b {quoted(picker.lasting('__blur', pane))}",
        ),
        ("set-hook", "-g", KEEPS, keeps()),
        ("set-hook", "-g", HOLDS, holds()),
        # A window can resize before its sidebar gets this far, and the hook finds no sidebar.
        ("resize-pane", "-t", pane, "-x", str(COLUMNS)),
    )
    return _start(folder, current, os.urandom(16).hex())


def _start(folder: str, current: str, key: str) -> int:
    """Draws the list from the last shared model and becomes fzf, so that no Python stays behind
    it. fzf ends the sidebar with `__done`, or becomes `__restart` to start it again."""
    _draw(folder, current, snapshot.saved())
    source = Path(folder, INPUT)
    source.write_text(rows(folder), encoding="utf-8")
    # Without the theme _draw() picked, so that each reload finds it again.
    env = {name: value for name, value in os.environ.items() if name != theme.PICKED}
    env.update({"FZF_API_KEY": key, FOLDER: folder, LAUNCHED: os.environ[theme.PICKED]})
    return become(["fzf", *fzf_args(folder)], env, str(source))


def become(argv: list[str], env: dict[str, str], source: str) -> int:
    """Replaces this process with `argv`, reading `source`."""
    fd = os.open(source, os.O_RDONLY)
    os.dup2(fd, 0)
    os.close(fd)
    os.execvpe(argv[0], argv, env)


def done(folder: str) -> None:
    """fzf's last act as the sidebar ends: its pane drops its tag and hook, and its folder goes."""
    pane = os.environ.get("TMUX_PANE", "")
    if pane:
        run.tmux(
            ("set-option", "-p", "-u", "-t", pane, tmux.SIDEBAR),
            ("set-hook", "-p", "-u", "-t", pane, BLUR),
        )
    if folder:
        shutil.rmtree(folder, ignore_errors=True)


def toggle(pane: str) -> None:
    """Closes the sidebar in `pane`'s window, or opens one down the window's left edge and gives it
    the focus. While sidebars are pinned, a window it closes one in stays bare until it opens
    one."""
    pane = pane or os.environ.get("TMUX_PANE", "")
    if not pane or not os.environ.get("TMUX"):
        raise picker.PickerError("the sidebar only runs inside tmux")
    fields = f"#{{pane_id}}\t#{{{tmux.SIDEBAR}}}\t#{{{LAYOUT}}}\t#{{window_layout}}\t#{{{PINNED}}}"
    found = run.output("tmux", "list-panes", "-F", fields, "-t", pane)
    if found is None:
        raise picker.PickerError(f"can't find pane {pane}")
    panes = [(line.split("\t", 4) + [""] * 4)[:5] for line in found.splitlines()]
    pinned = bool(panes) and panes[0][4] == ON
    if any(tag for _, tag, *_ in panes):
        bare = [("set-option", "-w", "-t", pane, HIDDEN, ON)] if pinned else []
        if not close([(pane_id, tag, saved) for pane_id, tag, saved, *_ in panes], bare):
            raise picker.PickerError("can't close the sidebar")
        return
    clear = [("set-option", "-w", "-u", "-t", pane, HIDDEN)] if pinned else []
    if not open_(pane, panes[0][3] if panes else "", focus=True, also=clear):
        raise picker.PickerError("can't open the sidebar")


def keeps() -> str:
    """The hook's commands that keep each sidebar down the left edge of its window through a
    layout. `run-shell -C` expands the formats in its commands, which a hook's own don't."""
    rejoin = (
        f"break-pane -d -s {SIDEBARS} ; select-layout ; "
        f"join-pane -hbdf -l {COLUMNS} -s {SIDEBARS} -t {FIRST}"
    )
    return f"if-shell -F {quoted(MISPLACED)} {quoted(f'run-shell -C {quoted(rejoin)}')}"


def holds() -> str:
    """The hook's commands that give each sidebar back its width when its window resizes."""
    resize = f"resize-pane -t {SIDEBARS} -x {COLUMNS}"
    return f"if-shell -F {quoted(RESIZED)} {quoted(f'run-shell -C {quoted(resize)}')}"


def quoted(text: str) -> str:
    """`text` as one argument to tmux's command parser, which expands `$` and `~` outside single
    quotes, and in double quotes takes a backslash before `\\`, `"` and `$`."""
    escaped = text.replace("\\", "\\\\").replace('"', '\\"').replace("$", "\\$")
    return f'"{escaped}"'


def launch() -> tuple[str, ...]:
    """The command a sidebar's pane runs. tmux-resurrect saves the command a pane's shell runs, so
    the sidebar runs under one: `switchboard sidebar`, then the fzf it becomes, which its start
    binding, `switchboard __listen`, marks. `; exit` keeps `sh` from exec'ing it."""
    return ("sh", "-c", f"{picker.lasting('sidebar')}; exit")


def open_(pane: str, layout: str, focus: bool, also: Sequence[Sequence[str]] = ()) -> str:
    """Opens a sidebar down the left edge of `pane`'s window, tagged, with the window's `layout`
    from before it, and runs `also` after. Its pane, or "" when tmux can't split the window."""
    split = (
        *("split-window", "-hbf" if focus else "-hbdf", "-l", str(COLUMNS)),
        *("-P", "-F", "#{pane_id}", "-t", pane, "-c", str(Path.home())),
    )
    opened = (run.output("tmux", *split, *launch()) or "").strip()
    if opened:
        # `-o`: fzf may already have recorded its port.
        run.tmux(
            ("set-option", "-p", "-t", opened, LAYOUT, layout),
            ("set-option", "-p", "-o", "-q", "-t", opened, tmux.SIDEBAR, STARTING),
            *also,
        )
    return opened


def close(panes: Sequence[tuple[str, str, str]], before: Sequence[Sequence[str]] = ()) -> bool:
    """Closes the sidebars among one window's `panes`, each a pane, its tag and its saved layout,
    after running `before`, and puts back the widths they took. False when tmux can't."""
    sidebars = [(pane_id, saved) for pane_id, tag, saved in panes if tag]
    others = [pane_id for pane_id, tag, _ in panes if not tag]
    kill = [("kill-pane", "-t", pane_id) for pane_id, _ in sidebars]
    after = [("display-message", "-p", "-t", others[0], "#{window_layout}")] if others else []
    now = run.tmux(*before, *kill, *after)
    if now is None:
        return False
    layout = _restored(sidebars[0][1], now) if sidebars else None
    if layout:
        run.tmux(("select-layout", "-t", others[0], layout))
    return True


def _restored(saved: str, now: str) -> str | None:
    """The window's layout from before the sidebar opened, which gives back the widths it took,
    with the focus and last-pane history tmux left `now` it has closed. tmux refuses it if the panes
    have changed."""
    try:
        layout, marks = json.loads(saved), {p["I"]: p for p in _panes(json.loads(now)["L"])}
        for cell in _panes(layout["L"]):
            for key in ("a", "l"):
                cell.pop(key, None)
                if key in marks.get(cell["I"], {}):
                    cell[key] = marks[cell["I"]][key]
    except (ValueError, KeyError, TypeError, AttributeError):
        return None
    return json.dumps(layout, separators=(",", ":"))


def _panes(cell: dict) -> Iterable[dict]:
    if cell.get("t") == "p":
        yield cell
    for child in cell.get("c", ()):
        yield from _panes(child)


def keys(folder: str) -> str:
    return picker.keys(folder, SKIP, "g:first,G:last,q:ignore")


def fzf_args(folder: str) -> list[str]:
    """The picker's keys without its hints, and nothing closes it: `q` does nothing, and so does
    Esc outside a search. Enter and a double click switch, through a binding that never accepts.
    `j` and `k` step over the gap above any cards, as many rows as a count says, Ctrl-D and
    Ctrl-U jump to the next row or card whose agent isn't idle, `g` and `G` go to either end, and a
    resize fits the gap again. The current item is highlighted across every column but the
    scrollbar's."""
    switch = shlex.join([*picker.command(), "__switch"])
    listen = shlex.join([*picker.command(), "__listen"])
    again = shlex.join([*picker.command(), "__rows0", folder])
    done = shlex.join([*picker.command(), "__done", folder])
    return [
        *picker.list_args(folder, None, keys(folder), ("", ""), "ignore", read0=True, held=HELD),
        "--highlight-line",
        f"--listen={HOST}:0",
        "--bind",
        f"start:execute-silent:{listen}",
        "--bind",
        f"load:transform:{LAND}",
        "--bind",
        f"resize:reload:{again}",
        "--bind",
        f"enter,double-click:transform:{switch} {{1}} {{2}}",
        "--bind",
        f"ctrl-c:execute-silent({done})+abort",
    ]


def listen() -> None:
    """fzf's start: its port and API key go on the sidebar's pane, where `refresh` finds them."""
    pane, port, key = (
        os.environ.get(name, "") for name in ("TMUX_PANE", "FZF_PORT", "FZF_API_KEY")
    )
    if pane and port:
        # A change while the sidebar started could have shared a model it missed.
        share = shlex.join([*picker.command(), "__share"])
        run.tmux(
            ("set-option", "-p", "-t", pane, tmux.SIDEBAR, f"{port} {key}"),
            ("run-shell", "-b", share),
        )


def switch(session: str, pane: str) -> str:
    """Switches the client viewing the sidebar, which tmux finds from `$TMUX_PANE`, and gives the
    actions that leave any search."""
    picker.taken(os.environ.get(FOLDER, ""))
    if not session:
        return ""
    picker.switch(session, pane)
    return picker.back("", HELD)


def redraw(folder: str, shared: str = "") -> str:
    """The items a poke reloads, from the model `__share` left at `shared`, else built again from
    tmux."""
    if not folder:
        return ""
    from switchboard import attention

    _draw(folder, attention.current_session() or "", shared)
    return rows(folder)


def view(folder: str) -> str:
    """Switches the sidebar's view, and reloads it: the cursor goes as `_aim` sends it."""
    picker.taken(folder)
    roster.flip(folder)
    return f"reload:{shlex.join([*picker.command(), '__rows0', folder])}"


def jump(folder: str, step: int) -> str:
    """`ctrl-d` and `ctrl-u`, as the picker's `jump`, on the list fzf shows: a row's pane is the
    one the tree gives it, and a card's or an agent item's is its agent's."""
    if os.environ.get("FZF_INPUT_STATE") == "enabled":
        return "delete-char" if step > 0 else "unix-line-discard"
    times = picker.taken(folder)
    try:
        shown = [tuple(key) for key in json.loads(Path(folder, SHOWN).read_text(encoding="utf-8"))]
    except (OSError, ValueError):
        return ""
    groups, folded = picker.cached(folder)
    tree = dict(line.split("\t")[:2] for line in picker.lines(groups, folded))
    panes = [_pane(key, tree) for key in shown]
    _, agents = _saved(folder)
    return picker.landing(panes, {agent.pane: agent.state for agent in agents}, step, times)


def _pane(key: Key, tree: dict[str, str]) -> str:
    if key[0] == ROW:
        return tree.get(key[1], "")
    return key[1] if key[0] in (CARD, AGENT) else ""


def move(folder: str, step: int) -> str:
    """Moves the item on the cursor's row of the list fzf shows, and reloads the list it leaves
    in `folder`, sparing the reload a start of its own: the load binding keeps the cursor on it.
    Until the last move's list lands, fzf shows the list from before it, so a quick second press
    moves the same item again, not the one that took its row."""
    picker.taken(folder)
    at = _cursor()
    try:
        shown = [tuple(key) for key in json.loads(Path(folder, SHOWN).read_text(encoding="utf-8"))]
    except (OSError, ValueError):
        return ""
    if not 0 < at <= len(shown):
        return ""
    if picker.shift(folder, _item(shown[at - 1], picker.cached(folder)[0]), step) is None:
        return ""
    listed = Path(folder, MOVED)
    listed.write_text(rows(folder), encoding="utf-8")
    return f"reload:cat {shlex.quote(str(listed))}"


def _item(key: Key, groups: Sequence[picker.Group]) -> list[str]:
    """The item a header's or a row's `key` names in `groups`, else none."""
    for group in groups:
        if key == (HEAD, group["title"]):
            return group.get("item", [])
        if key[0] != ROW:
            continue
        for row, item in zip(group["rows"], group.get("items", ()), strict=False):
            if row.partition("\t")[0] == key[1]:
                return item
    return []


def rows(folder: str) -> str:
    """The list cached in `folder` in its view: the tree then any cards, or the agents, fitted to
    fzf's rows and columns."""
    groups, folded = picker.cached(folder)
    height, columns = _size()
    found, agents = _saved(folder)
    if roster.drawn(folder)[0] == roster.AGENTS:
        shown = roster.items(agents, columns - EDGE)
    else:
        listed = [_placed(line, columns - EDGE) for line in picker.lines(groups, folded)]
        shown = [*listed, *cards.stack(found, height - len(listed), columns - EDGE)]
    _aim(folder, [_key(item, groups) for item in shown])
    return "".join(f"{item}\0" for item in shown)


def _placed(line: str, width: int) -> str:
    """A compact line, with any dot it has in the last but one of fzf's `width` columns, so that a
    blank column keeps it off the highlight's edge, and any rule reaching it, and any band across
    them all. Short of room, the dot stays where it is."""
    session, pane, group, display = line.split("\t", 3)
    text, apart, dot = display.partition(picker.APART)
    if apart:
        room = width - 1 - len(picker.plain(text + dot).replace(picker.FILL, ""))
        drawn = picker.fill(text, room) if picker.FILL in text else text + " " * room
        display = drawn + dot
    return f"{session}\t{pane}\t{group}\t{picker.widen(display, width)}"


Key = tuple[str, ...]


def _key(item: str, groups: Sequence[picker.Group]) -> Key:
    """Who an item is across redraws: a row's session, a header's repo, or a card's or an agent
    item's agent."""
    session, pane, group = item.split("\t", 3)[:3]
    if group == AGENT:
        return (AGENT, pane)
    if group == NONE:
        return (NONE,)
    if group.isdecimal():
        return (ROW, session) if session else (HEAD, groups[int(group)]["title"])
    if group == cards.GAP:
        return (cards.GAP,)
    if group == picker.RULE:
        return (picker.RULE,)
    return (CARD, pane) if session else (MORE,)


def _aim(folder: str, new: list[Key]) -> None:
    """Leaves `new` for the load binding, with where in it each row's item of the list fzf shows
    goes. A list in the other view than fzf's sends every row to the agent view's top, or the
    tree's current session."""
    try:
        old = [tuple(key) for key in json.loads(Path(folder, SHOWN).read_text(encoding="utf-8"))]
    except (OSError, ValueError):
        old = []
    if old and _agents(old) != _agents(new):
        old = [(TOP,) if _agents(new) else (ROW, roster.drawn(folder)[1])] * len(old)
    moves = [f"pos({n + 1})" for n in steady(old, new)]
    at = _cursor()
    if 0 < len(new) < at <= len(old):
        # fzf cuts the cursor's row to the new list's last.
        moves[len(new) - 1] = moves[at - 1]
    Path(folder, NEXT).write_text(json.dumps(new), encoding="utf-8")
    Path(folder, MOVES).write_text("".join(f"{move}\n" for move in moves), encoding="utf-8")


def _agents(keys: Sequence[Key]) -> bool:
    """Whether `keys` are the agent view's."""
    return bool(keys) and keys[0][0] in (AGENT, NONE, TOP)


def steady(old: Sequence[Key], new: Sequence[Key]) -> list[int]:
    """Where in `new` each of `old`'s items goes, by index: to itself, else to the nearest of its
    kind that's left, after it then before it. A row's or a header's kind is the list, failing
    which it goes to the first row. A card's kind is the cards, failing which it goes to the newest
    card, or the list's last row. `+N more` and the gap go to the first card, or the list's last
    row. An agent item's kind is the agents, failing which it goes to the top, as `TOP` does."""
    where: dict[Key, int] = {}
    for n, key in enumerate(new):
        where.setdefault(key, n)
    listed = [n for n, key in enumerate(new) if key[0] in LISTED] or [0]
    stacked = [n for n, key in enumerate(new) if key[0] == CARD] or listed[-1:]
    moves = []
    for i, key in enumerate(old):
        if key in where:
            moves.append(where[key])
            continue
        if key[0] in LISTED:
            kinds, last = LISTED, listed[0]
        elif key[0] == CARD:
            kinds, last = (CARD,), stacked[-1]
        elif key[0] in (AGENT, NONE, TOP):
            kinds, last = ((AGENT,) if key[0] == AGENT else ()), 0
        else:
            kinds, last = (), stacked[0]
        around = (*old[i + 1 :], *reversed(old[:i]))
        moves.append(next((where[k] for k in around if k[0] in kinds and k in where), last))
    return moves


def blur(pane: str) -> None:
    """The focus has left `pane`: asks its sidebar's fzf to park its cursor."""
    found = (run.output("tmux", "show-options", "-p", "-v", "-t", pane, tmux.SIDEBAR) or "").split()
    if len(found) == 2:
        _post(*found, f"transform:{shlex.join([*picker.command(), '__park'])}")


def park(folder: str) -> str:
    """The action that moves fzf's cursor to the current session's row, else to the header of the
    fold that hides it. A search's rows, and the agent view's, aren't the session's to take."""
    if not folder or not _cursor():
        return ""
    from switchboard import attention

    current = attention.current_session()
    try:
        shown = [tuple(key) for key in json.loads(Path(folder, SHOWN).read_text(encoding="utf-8"))]
        groups, _ = picker.cached(folder)
    except (OSError, ValueError):
        return ""
    keys: list[Key] = [(ROW, current)] if current else []
    for group in groups:
        if any(row.startswith(f"{current}\t") for row in group["rows"]):
            parent = group.get("parent")
            above = [groups[parent]["title"]] if parent is not None else []
            keys += [(HEAD, title) for title in (group["title"], *above)]
    return next((f"pos({shown.index(key) + 1})" for key in keys if key in shown), "")


def _cursor() -> int:
    """The cursor's row in the list fzf shows, from 1, or 0 while a search filters it."""
    if os.environ.get("FZF_INPUT_STATE") == "enabled" and os.environ.get("FZF_QUERY"):
        return 0
    found = os.environ.get("FZF_POS", "")
    return int(found) if found.isdecimal() else 0


def _size() -> tuple[int, int]:
    """fzf's rows and columns: its own in a reload, else the terminal's that it's about to fill."""
    lines, columns = (os.environ.get(name, "") for name in ("FZF_LINES", "FZF_COLUMNS"))
    if lines.isdecimal() and columns.isdecimal():
        return int(lines), int(columns)
    size = shutil.get_terminal_size((COLUMNS, 0))
    return size.lines, size.columns


def _saved(folder: str) -> tuple[list[cards.Card], list[roster.Entry]]:
    """The cards and the agent view's entries cached in `folder`, drawn in the theme the list
    was."""
    try:
        saved = json.loads(Path(folder, CARDS).read_text(encoding="utf-8"))
    except OSError:
        return [], []
    os.environ[theme.PICKED] = saved["theme"]
    return [cards.Card(**card) for card in saved["cards"]], roster.loaded(saved.get("agents", []))


def wake(panes: Iterable[tmux.Pane], own: str = "") -> tuple[list[str], list[str]]:
    """The endpoints of the sidebars but `own`: those a client views, and the rest. A window linked
    into several sessions is viewed through any."""
    viewed: dict[str, bool] = {}
    for pane in panes:
        if " " in pane.sidebar and pane.id != own:
            viewed[pane.sidebar] = viewed.get(pane.sidebar, False) or pane.viewed
    return [e for e, seen in viewed.items() if seen], [e for e, seen in viewed.items() if not seen]


def share() -> None:
    """Builds the model once, for this tmux server's sidebars, and pokes them to redraw from it."""
    snapshot.once(_share)


def _share() -> None:
    from switchboard import model, projects

    sessions = tmux.sessions()
    panes = tmux.panes()
    viewed, rest = wake(panes)
    if not viewed and not rest:
        return
    found = model.build(sessions, panes, projects.load(), git_status=False)
    shared = snapshot.save(found)
    poke(viewed, shared)
    if viewed and rest:
        # So that the sidebars no one sees don't hold up the ones someone does.
        time.sleep(LATER)
    poke(rest, shared)


def nudge(own: str, panes: Iterable[tmux.Pane] | None = None) -> None:
    """After a change that's only in how the sidebars draw, such as the order or the view, pokes
    every sidebar but `own`, those a client views first, to redraw from the model last shared."""
    viewed, rest = wake(tmux.panes() if panes is None else panes, own)
    poke([*viewed, *rest], snapshot.saved())


def settle(own: str) -> None:
    """After a move: once no other move has come for `SETTLE` seconds, has every sidebar but `own`
    redraw, from a process of its own, so that the move isn't held up and a run of quick moves
    redraws them once."""
    token = snapshot.mark()
    if not token:
        nudge(own)
        return
    subprocess.Popen(
        [*picker.command(), "__settle", own, token],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


def settled(own: str, token: str) -> None:
    """`settle`'s own process: the nudge, unless a move since has left word of its own."""
    time.sleep(SETTLE)
    if snapshot.marked() == token:
        nudge(own)


def poke(endpoints: Iterable[str], shared: str = "") -> None:
    """Asks each sidebar's fzf to reload, without waiting for its answer, from the model at
    `shared` if there is one. A dead one refuses the connection at once."""
    redraw = [*picker.command(), "__redraw", *filter(None, [shared])]
    action = f"reload:{shlex.join(redraw)}"
    for endpoint in endpoints:
        port, _, key = endpoint.partition(" ")
        _post(port, key, action)


def follow() -> None:
    """After a poke's redraw, which recolours the list but not fzf: when the theme has changed
    since fzf started, asks fzf to become `__restart`. Deciding here, in the sidebar's own fzf,
    finds the theme as the sidebar does, whoever poked it."""
    if restarts(os.environ.get(LAUNCHED, ""), os.environ.get(theme.PICKED, "")):
        action = f"become:{shlex.join([*picker.command(), '__restart'])}"
        _post(os.environ.get("FZF_PORT", ""), os.environ.get("FZF_API_KEY", ""), action)


def restarts(launched: str, now: str) -> bool:
    """Whether a sidebar whose fzf started in the `launched` theme starts again, now that the
    theme is `now`. One started by an older switchboard recorded none, and keeps reloading."""
    return bool(launched and now) and launched != now


def restart(folder: str) -> int:
    """What fzf becomes to start the sidebar again: the cursor's item becomes the list fzf shows,
    as at the first draw, so that the new fzf's cursor lands on it, and its folds stay."""
    at = _cursor()
    try:
        old = json.loads(Path(folder, SHOWN).read_text(encoding="utf-8")) if folder else []
    except (OSError, ValueError):
        old = []
    if 0 < at <= len(old):
        Path(folder, SHOWN).write_text(json.dumps(old[at - 1 : at]), encoding="utf-8")
    if not folder:
        return 1
    from switchboard import attention

    return _start(folder, attention.current_session() or "", os.environ.get("FZF_API_KEY", ""))


def _post(port: str, key: str, action: str) -> None:
    body = action.encode()
    head = f"POST / HTTP/1.1\r\nx-api-key: {key}\r\ncontent-length: {len(body)}\r\n\r\n"
    with (
        contextlib.suppress(OSError, ValueError, OverflowError),
        socket.create_connection((HOST, int(port)), timeout=TIMEOUT) as conn,
    ):
        conn.sendall(head.encode() + body)


def _draw(folder: str, current: str, shared: str = "") -> None:
    """Renders the compact list into `folder`, keeping the repos folded there folded, with the
    cards for every session but `current`. The model comes from `shared` when it lists `current`,
    else from tmux: a new session's sidebar can start before a share has built a model with it in,
    and its cursor would have no row to land on."""
    from switchboard import model

    os.environ[theme.PICKED] = theme.detect()
    found = snapshot.load(shared) if shared else None
    if found is not None and current and not _lists(found, current):
        found = None
    found = model.load(git_status=False) if found is None else model.ordered(found)
    picker.store(folder, found, current, compact=True)
    every = [*(row for repo in found.repos for row in repo.rows), *found.other]
    shown = cards.build((agent for row in every for agent in row.agents), current)
    saved = {
        "theme": os.environ[theme.PICKED],
        "cards": [dataclasses.asdict(c) for c in shown],
        "agents": roster.saved(roster.entries(found, current)),
    }
    Path(folder, CARDS).write_text(json.dumps(saved), encoding="utf-8")
    _arrive(folder, current)


def _lists(found: Model, session: str) -> bool:
    every = (*(row for repo in found.repos for row in repo.rows), *found.other)
    return any(row.session.name == session for row in every)


def _arrive(folder: str, current: str) -> None:
    """Keeps the shared view, and the clients viewing the sidebar's window. In the agent view, a
    client come to view it since the last draw sends the cursor to the top row."""
    pane = os.environ.get("TMUX_PANE", "")
    fields = f"#{{window_id}}\t#{{{roster.OPTION}}}"
    found = run.tmux(
        ("display-message", "-p", "-t", pane, fields),
        ("list-clients", "-F", "#{client_name}\t#{window_id}"),
    )
    if found is None:
        return
    first, *clients = found.splitlines() or [""]
    window, _, value = first.partition("\t")
    view = roster.chosen(value)
    viewers = sorted(name for name, _, at in (c.partition("\t") for c in clients) if at == window)
    try:
        before = json.loads(Path(folder, VIEWERS).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        before = None
    roster.keep(folder, view, current)
    Path(folder, VIEWERS).write_text(json.dumps(viewers), encoding="utf-8")
    if view != roster.AGENTS or before is None or not set(viewers) - set(before):
        return
    try:
        old = json.loads(Path(folder, SHOWN).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if _agents([tuple(key) for key in old]):
        Path(folder, SHOWN).write_text(json.dumps([(TOP,)] * len(old)), encoding="utf-8")
