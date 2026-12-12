"""The picker: tmux sessions in fzf, grouped by repo with their agents, switching the client that
opened it.

Each fzf line is `session<TAB>pane<TAB>group<TAB>display`, with only the display shown. The pane is
where picking the line lands: an agent row's own, a worktree row's most urgent agent's, or none. A
repo header has no session. Folding and moving reload the lines from a cache in a temporary folder,
so they never re-run git. The cache also names the item each line is, in `order`'s terms, which
`J` and `K` move. A fold is saved by its header's item in `state`'s file, so that the picker and
every sidebar fold the same groups and repos.

The current session's row wears a band, a background painted into its line across the list's
width in the colour of fzf's cursor, so that no gap shows when the cursor sits on it. fzf's pointer
tells the cursor apart.
"""

from __future__ import annotations

import dataclasses
import json
import os
import pickle
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unicodedata
from collections import Counter
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from switchboard import order, run, state, theme
from switchboard import panestate as ps
from switchboard.order import OTHER

if TYPE_CHECKING:
    from switchboard.model import Model, Row
    from switchboard.tmux import Pane

MIN_FZF = (0, 59)
RULE = "rule"  # the group field of the rule after the last group, which `j` and `k` step over
DIGITS = "0,1,2,3,4,5,6,7,8,9"
HELD = f"j,k,J,K,g,G,/,q,[,],{DIGITS}"
# fzf drops any change to the query made while its input is hidden, which Esc's transform ends with,
# so `/` clears the query once the input shows, and Esc only searches for nothing.
SEARCH_KEYS = "show-input+clear-query+unbind({})"
BACK_KEYS = "search()+hide-input+rebind({})"
HINT = "[/] view · j/k move · J/K reorder · / search · tab fold · ↵ switch · q/esc close"
SEARCH_HINT = "↑/↓ move · tab fold · ↵ switch · esc back"
LOOK = ("--layout=reverse", "--height=100%", "--border=none", "--margin=0", "--padding=0")
SHARE = 60  # the preview's percent of the width
PREVIEW = f"right,{SHARE}%,border-left,noinfo"
EDGE = 3  # fzf's pointer and marker columns, and the one it keeps for a scrollbar

DOT, DOT_FILL = "\ueabc", "\uf111"  # nf-cod-circle, nf-fa-circle
OPEN, SHUT = "\uf0d7", "\uf0da"  # nf-fa-caret_down, nf-fa-caret_right
HERE = "\uf192"  # nf-fa-circle_dot
ICON = {ps.NEEDS: DOT_FILL, ps.DONE: DOT_FILL, ps.WORKING: DOT_FILL, ps.IDLE: DOT}
WORD = {ps.NEEDS: "needs you", ps.DONE: "done", ps.WORKING: "working", ps.IDLE: "idle"}
SGR = {ps.NEEDS: "red", ps.DONE: "green", ps.WORKING: "peach", ps.IDLE: "green"}
SUMMED = (ps.NEEDS, ps.DONE, ps.WORKING)
TEXT, BOLD, DIM, LINE = "text", "bold text", "subtext0", "overlay1"
GROUP = "bold mauve"
MUTED, CURRENT = "dim overlay0", "bold green"
BAND = "surface0"
RESET = "\033[0m"
WIDTH, NARROW = 40, 24
NARROW_TITLE = NARROW  # a shut header with its dot as wide as a worktree row
APART = "\t"  # a compact line's dot is a field of its own, which the sidebar places
FILL = "\x1f"  # a compact line's rule, which the sidebar draws to its edge
RULED = "─"
INDENT = "  "  # a group's repos in the full list
STYLES = re.compile(r"\x1b\[[0-9;]*m")

MODEL, FOLDED, AGENTS, SOURCE = "model.json", "folded.json", "agents.json", "source.pickle"
COUNT = "count"
FOLDS = "folded"

Group = dict[str, Any]


class PickerError(Exception):
    pass


def pick() -> int:
    if not os.environ.get("TMUX"):
        raise PickerError("the picker only runs inside tmux")
    problem = fzf_problem()
    if problem:
        raise PickerError(problem)
    client, current = pinned()
    if not client:
        raise PickerError("can't find the tmux client to switch")
    from switchboard import model, roster

    # The preview, which fzf runs, inherits it.
    os.environ[theme.PICKED] = theme.detect()
    found = model.load()
    view = roster.remembered()
    folder = tempfile.mkdtemp(prefix="switchboard-")
    try:
        groups = store(folder, found, current, across=list_width())
        agents = roster.saved(roster.entries(found, current))
        Path(folder, AGENTS).write_text(json.dumps(agents), encoding="utf-8")
        roster.keep(folder, view, current)
        at = cursor(groups, current) if view == roster.TREE else None
        result = subprocess.run(
            ["fzf", *fzf_args(folder, at)],
            input=rows(folder),
            stdout=subprocess.PIPE,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    if result.returncode == 130:
        return 130
    if result.returncode not in (0, 1):
        raise PickerError(f"fzf exited with status {result.returncode}")
    session, pane = [*result.stdout.split("\t"), "", ""][:2]
    if session and not switch(session, pane, client):
        raise PickerError(f"can't switch to {session}")
    return 0


def switch(session: str, pane: str, client: str = "") -> bool:
    """Switches the client to `pane`, else to `session`: the pane may have closed since the list
    was drawn."""
    flags = ("-c", client) if client else ()
    targets = (pane, f"={session}") if pane else (f"={session}",)
    return any(run.tmux(("switch-client", *flags, "-t", target)) is not None for target in targets)


def fzf_problem(who: str = "the picker") -> str | None:
    words = (run.output("fzf", "--version") or "").split()
    found = words[0] if words else "none"
    parts = found.split(".")
    numbers = [int(part) for part in parts[:2] if part.isdecimal()]
    if len(numbers) == 2 and tuple(numbers) >= MIN_FZF:
        return None
    return f"{who} needs fzf {'.'.join(map(str, MIN_FZF))} or newer; found {found}"


def pinned() -> tuple[str, str]:
    """The client and its session, read once: later, tmux's idea of the current client can move."""
    out = run.output("tmux", "display-message", "-p", "#{client_name}\t#{session_name}")
    client, _, session = (out or "").removesuffix("\n").partition("\t")
    return client, session


def stepping(skip: Sequence[str]) -> str:
    """A shell test that echoes its last word when the cursor's group is one of `skip`."""
    return "[ " + " -o ".join(f"{{3}} = {each}" for each in skip) + " ] && echo"


def keys(folder: str, skip: Sequence[str] = (RULE,), rest: str = "g:first,G:last,q:abort") -> str:
    """`j` and `k`, and the arrow keys, step over any line whose group is one of `skip`. Digits
    typed first, as in vim, are a count that `__count` steps by instead of one."""
    count = shlex.quote(str(Path(folder, COUNT)))

    def bind(names: str, move: str) -> str:
        many = f"{shlex.join([*command(), '__count', folder, move])} {{3}} {' '.join(skip)}"
        again = f"if [ -s {count} ]; then {many}; else {stepping(skip)} {move}; fi"
        return f"{names}:{move}+transform({again})"

    return ",".join((bind("j,down", "down"), bind("k,up", "up"), rest))


def counting(folder: str) -> list[str]:
    """The bindings that build a count in `folder`, a digit at a time. A count can't start
    with 0."""
    count = shlex.quote(str(Path(folder, COUNT)))
    return [
        "--bind",
        f'1,2,3,4,5,6,7,8,9:execute-silent(printf %s "$FZF_KEY" >> {count})',
        "--bind",
        f"0:execute-silent([ -s {count} ] && printf 0 >> {count})",
    ]


def taken(folder: str) -> int:
    """The count typed in `folder`, else 1, which it drops: a key that runs switchboard takes
    the count, whether or not it uses it."""
    if not folder:
        return 1
    path = Path(folder, COUNT)
    try:
        typed = path.read_text(encoding="utf-8")
        path.unlink()
    except OSError:
        return 1
    return int(typed) if typed.isdecimal() and int(typed) else 1


def counted(folder: str, move: str, field: str, skip: Sequence[str]) -> str:
    """The fzf actions that finish a counted `j` or `k`, whose first step fzf has taken and
    landed on `field`'s line. A count past the list's end stops there."""
    times = taken(folder)
    total = os.environ.get("FZF_TOTAL_COUNT", "")
    if total.isdecimal():
        times = min(times, int(total))
    over = [move] if field in skip else []
    return "+".join(over + [f"{move}+transform({stepping(skip)} {move})"] * (times - 1))


def fzf_args(folder: str, at: int | None) -> list[str]:
    preview = shlex.join([*command(), "__preview"])
    return [
        *list_args(folder, at, keys(folder), (HINT, SEARCH_HINT), "abort"),
        f"--preview={preview} {{1}} {{2}} {shlex.quote(folder)} {{3}}",
        f"--preview-window={PREVIEW}",
        "--bind",
        "enter:transform:[ -n {1} ] && echo accept",
    ]


def list_args(
    folder: str,
    at: int | None,
    keys: str,
    hints: tuple[str, str],
    leave: str,
    read0: bool = False,
    held: str = HELD,
) -> list[str]:
    """Search starts off: `/` shows an empty input line, and Esc then hides it and shows every line
    again. Out of a search, Esc does `leave`. A search types the `held` keys rather than doing
    theirs."""
    hint, search_hint = hints
    count = shlex.quote(str(Path(folder, COUNT)))
    fold = shlex.join([*command(), "__fold0" if read0 else "__fold", folder])
    view = shlex.join([*command(), "__view0" if read0 else "__view", folder])
    move = shlex.join([*command(), "__move0" if read0 else "__move", folder])
    jump = shlex.join([*command(), "__jump0" if read0 else "__jump", folder])
    out = shlex.quote(back(hint, held))
    esc = f'rm -f {count}; [ "$FZF_INPUT_STATE" = enabled ] && printf %s {out} || echo {leave}'
    args = [
        "--ansi",
        *(["--read0"] if read0 else []),
        "--no-sort",
        *LOOK,
        "--no-info",
        "--prompt=> ",
        f"--color=bg+:{theme.hexed(BAND)}",
        "--no-input",
        "--bind",
        keys,
        *counting(folder),
        "--bind",
        f"/:{SEARCH_KEYS.format(held)}{_change_header(search_hint)}",
        "--bind",
        f"esc:transform:{esc}",
        "--delimiter=\t",
        "--with-nth=4",
        "--with-shell=sh -c",
        *([f"--header={_hints(hint)}"] if hint else []),
        "--bind",
        f"tab:transform:{fold} {{3}}",
        "--bind",
        f"[,]:transform:{view}",
        "--bind",
        f"J:transform:{move} 1",
        "--bind",
        f"K:transform:{move} -1",
        "--bind",
        f"alt-j:transform:{move} 1",
        "--bind",
        f"alt-k:transform:{move} -1",
        "--bind",
        f"ctrl-d:transform:{jump} 1",
        "--bind",
        f"ctrl-u:transform:{jump} -1",
    ]
    if at:
        args += ["--bind", f"load:pos({at})+unbind(load)"]
    return args


def list_width() -> int:
    """The columns of the picker's list that a line fills, beside the preview."""
    columns = shutil.get_terminal_size().columns
    return columns - columns * SHARE // 100 - EDGE


def widen(display: str, width: int) -> str:
    """`display`, its band reaching one column short of `width` if it has one: fzf settings that
    narrow the list by a column, such as a wider pointer, would otherwise cut the row short."""
    if not display.startswith(f"\033[{theme.background(BAND)}m"):
        return display
    space = " " * (width - 1 - columns(plain(display)))
    return f"{display.removesuffix(RESET)}{space}{RESET}"


def columns(text: str) -> int:
    """The terminal columns `text` takes: two for a wide character, such as CJK or most emoji."""
    return sum(2 if unicodedata.east_asian_width(char) in "WF" else 1 for char in text)


def dedent(display: str, cut: int) -> str:
    """`display` without its first `cut` columns, which are blank, keeping any band it wears."""
    band = f"\033[{theme.background(BAND)}m"
    worn = band if display.startswith(band) else ""
    return worn + display[len(worn) + cut :]


def _banded(display: str) -> str:
    """`display` on the band, which every reset in it sets again."""
    band = f"\033[{theme.background(BAND)}m"
    return f"{band}{display.replace(RESET, RESET + band)}{RESET}"


def back(hint: str, held: str = HELD) -> str:
    """The actions that leave a search."""
    return f"{BACK_KEYS.format(held)}{_change_header(hint)}"


def render(found: Model, current: str, compact: bool = False, across: int = 0) -> list[Group]:
    """Each fold's title, its header open and shut, and its lines: the repos, under a divider for
    each config group when any repo has one, then "other". A group's divider is a fold of its own,
    with no lines, whose index its repos' folds carry as `parent`, and folding it hides them all.
    The full list indents a group's repos. The compact list keeps its columns for names instead,
    and ends the last group with a plain rule, the next fold's `above`. It has no agent lines,
    counts or git status, and cuts long names short. Its shut header shows the fold's
    most urgent dot instead, so that a fold never hides one. Its dots come after `APART`, and its
    rules are a `FILL`, for the sidebar to place and draw, and it fills the current session's
    band too. Otherwise the band fills `across` columns."""
    folds = _folds(found)
    every = [row for fold in folds for row in fold.rows]
    width = min(NARROW if compact else WIDTH, max((len(_name(row)) for row in every), default=0))
    status_width = 0 if compact else max((len(_status(row)) for row in every), default=0)
    nested = not compact and any(fold.group for fold in folds)
    span = 2 + width + (2 + status_width if status_width else 0) + 3
    span = span if compact else max(span + (len(INDENT) if nested else 0), WIDTH)
    groups: list[Group] = []
    for index, fold in enumerate(folds):
        indent = INDENT if nested and fold.parent is not None else ""
        body: list[str] = []
        items: list[list[str]] = []
        for row in fold.rows:
            display = indent + _worktree(row, current, width, status_width, compact)
            if row.session.name == current:
                display = widen(_banded(display), across)
            target = row.target
            body.append(_line(row.session.name, target.id if target else "", index, display))
            key = order.row_key(row)
            items.append(["row", fold.key, key])
            items += [["agent", key, agent.id] for agent in (() if compact else row.agents)]
            body += [
                _line(
                    row.session.name,
                    agent.id,
                    index,
                    indent + _agent(agent, n == len(row.agents) - 1),
                )
                for n, agent in enumerate(() if compact else row.agents)
            ]
        shown = {} if compact else fold.counts
        name = _cut(fold.name, NARROW_TITLE) if compact else fold.name
        state = ps.most_urgent(fold.counts) if compact else None
        dot = f" {APART}{sgr(SGR[state], ICON[state])}" if state else ""
        heads = [
            indent + _header(caret, name, shown, GROUP if fold.group else BOLD)
            for caret in (OPEN, SHUT)
        ]
        if fold.group:
            heads = [_ruled(head, span, compact) for head in heads]
            dot = (dot or APART) if compact else ""
        group: Group = {
            "title": fold.title,
            "name": fold.name,
            "open": _line("", "", index, heads[0] + (APART if compact and fold.group else "")),
            "shut": _line("", "", index, heads[1] + dot),
            "rows": body,
            "item": fold.item,
            "items": items,
        }
        if fold.parent is not None:
            group["parent"] = fold.parent
            group["group"] = folds[fold.parent].name
        if fold.above and compact:
            group["above"] = f"\t\t{RULE}\t{_ruled('', span, compact)}{APART}"
        groups.append(group)
    return groups


def _ruled(text: str, span: int, compact: bool) -> str:
    """`text`, then a rule to the edge: the sidebar's, which it draws, else the list's `span`."""
    gap = " " if text else ""
    if compact:
        return f"{text}{gap}{FILL}"
    return f"{text}{gap}{sgr(LINE, RULED * max(3, span - len(plain(text + gap))))}"


def fill(text: str, room: int) -> str:
    """`text` with its `FILL` drawn as a rule `room` columns long."""
    return text.replace(FILL, sgr(LINE, RULED * max(0, room)))


def plain(text: str) -> str:
    return STYLES.sub("", text)


@dataclass
class _Fold:
    title: str
    name: str
    counts: Counter[str]
    rows: Sequence[Row] = ()
    parent: int | None = None
    group: bool = False
    above: bool = False
    item: list[str] = dataclasses.field(default_factory=list)
    key: str = ""


def _folds(found: Model) -> list[_Fold]:
    """What `render` draws, fold by fold. A group's title ends in `/`, which no repo's can."""
    grouping = any(repo.group for repo in found.repos)
    folds: list[_Fold] = []
    section: int | None = None
    for repo in found.repos:
        group = repo.group if grouping else None
        if not group:
            section = None
        elif section is None or folds[section].title != f"{group.name}/":
            section = len(folds)
            item = ["group", group.name]
            folds.append(_Fold(f"{group.name}/", str(group), Counter(), group=True, item=item))
        if section is not None:
            folds[section].counts.update(repo.counts)
        label = repo.label
        name = (label.short if section is not None else str(label)) if label else repo.name
        item = ["repo", group.name if group else "", repo.path]
        fold = _Fold(repo.title, name, repo.counts, repo.rows, section, item=item, key=repo.path)
        folds.append(fold)
    if found.other:
        counts = Counter(row.state for row in found.other if row.state)
        folds.append(_Fold("other", "other", counts, found.other, item=[OTHER], key=OTHER))
    after = next((n for n, fold in enumerate(folds) if fold.group), None)
    if after is not None:
        last = max(n for n, fold in enumerate(folds) if fold.parent is not None)
        if last + 1 < len(folds):
            folds[last + 1].above = True
    return folds


def lines(groups: Sequence[Group], folded: Iterable[int] = ()) -> Iterator[str]:
    return (line for line, _ in _walk(groups, folded))


def _walk(groups: Sequence[Group], folded: Iterable[int] = ()) -> Iterator[tuple[str, list]]:
    """Each line fzf shows, with the item it is, or `[]` for a rule."""
    folded = set(folded)
    for index, group in enumerate(groups):
        if group.get("parent") in folded:
            continue
        if "above" in group:
            yield group["above"], []
        shut = index in folded
        yield group["shut" if shut else "open"], group.get("item", [])
        if not shut:
            yield from zip(group["rows"], group.get("items", ()), strict=False)


def cursor(groups: Sequence[Group], session: str, folded: Iterable[int] = ()) -> int | None:
    """The position of `session`'s worktree line, counting from 1."""
    shown = enumerate(lines(groups, folded), 1)
    found = (n for n, line in shown if line.partition("\t")[0] == session)
    return next(found, None) if session else None


def group_of(folder: str, fold: str) -> str:
    """The name of the group that holds the fold numbered `fold`, as its header shows it, or ""."""
    if not (folder and fold.isdecimal()):
        return ""
    try:
        groups, _ = cached(folder)
    except (OSError, ValueError):
        return ""
    index = int(fold)
    return groups[index].get("group", "") if index < len(groups) else ""


def rows(folder: str) -> str:
    """The list in `folder`, in its view."""
    from switchboard import roster

    if roster.drawn(folder)[0] == roster.AGENTS:
        found = roster.loaded(json.loads(Path(folder, AGENTS).read_text(encoding="utf-8")))
        return "".join(f"{line}\n" for line in roster.lines(found))
    groups, folded = cached(folder)
    return "".join(f"{line}\n" for line in lines(groups, folded))


def view(folder: str) -> str:
    """Switches the picker's view, and gives the fzf actions that reload it with the cursor on the
    agent view's top row, or the tree's current session."""
    from switchboard import roster

    taken(folder)
    shown = roster.flip(folder)
    groups, folded = cached(folder)
    at = cursor(groups, roster.drawn(folder)[1], folded) if shown == roster.TREE else None
    reload = f"reload:{shlex.join([*command(), '__rows', folder])}"
    return f"pos({at or 1})+{reload}"


def fold(folder: str, group: str, read0: bool = False) -> str:
    """Toggles `group`'s fold, and gives the fzf actions that reload the lines with the cursor
    on its header. While searching, positions in fzf's list aren't ours to know. Out of a search,
    fzf still reports the last search's query, though it no longer filters. An item in no group,
    such as a sidebar's card, folds nothing."""
    taken(folder)
    if not group.isdecimal():
        return ""
    groups, folded = cached(folder)
    index = int(group)
    item = groups[index].get("item", [])
    mine = [groups[n].get("item", []) for n in sorted(folded) if n < len(groups)]
    saved = state.update(lambda saved: _toggled(saved, item, mine))
    folded = _shut(groups, saved) if saved is not None else folded ^ {index}
    Path(folder, FOLDED).write_text(json.dumps(sorted(folded)), encoding="utf-8")
    from switchboard import sidebar

    sidebar.settle(os.environ.get("TMUX_PANE", ""))
    reload = f"reload:{shlex.join([*command(), '__rows0' if read0 else '__rows', folder])}"
    if os.environ.get("FZF_INPUT_STATE") == "enabled" and os.environ.get("FZF_QUERY"):
        return reload
    above = 1 if "above" in groups[index] else 0
    header = 1 + above + sum(1 for _ in lines(groups[:index], folded))
    return f"pos({header})+{reload}"


def store(
    folder: str, found: Model, current: str, compact: bool = False, across: int = 0
) -> list[Group]:
    """Renders `found` into `folder`, as `render` does, with the saved folds folded, and keeps what
    it drew from for a move to draw again. Until a fold is first saved, the folds folded in
    `folder` stay folded."""
    groups = render(found, current, compact, across)
    saved = state.load()
    if FOLDS in saved:
        folded = _shut(groups, saved)
    else:
        try:
            before, folded = cached(folder)
        except (OSError, ValueError):
            before, folded = [], set()
        shut = {before[index]["title"] for index in folded if index < len(before)}
        folded = {index for index, group in enumerate(groups) if group["title"] in shut}
    Path(folder, MODEL).write_text(json.dumps(groups), encoding="utf-8")
    Path(folder, FOLDED).write_text(json.dumps(sorted(folded)), encoding="utf-8")
    Path(folder, SOURCE).write_bytes(pickle.dumps((found, current, compact, across)))
    return groups


def move(folder: str, step: int) -> str:
    """Moves the item on the cursor's line `step` places among its siblings, as `shift` does, and
    gives the fzf actions that reload the lines with the cursor on it."""
    taken(folder)
    at = os.environ.get("FZF_POS", "")
    groups, folded = cached(folder)
    shown = [item for _, item in _walk(groups, folded)]
    if not (at.isdecimal() and 0 < int(at) <= len(shown)):
        return ""
    item = shown[int(at) - 1]
    groups = shift(folder, item, step)
    if groups is None:
        return ""
    _, folded = cached(folder)
    shown = [each for _, each in _walk(groups, folded)]
    reload = f"reload:{shlex.join([*command(), '__rows', folder])}"
    return f"pos({shown.index(item) + 1})+{reload}"


def shift(folder: str, item: Sequence[str], step: int) -> list[Group] | None:
    """Moves `item` `step` places among its siblings, saves the order, stores the list again in
    `folder` and has every other sidebar redraw once the moves settle. None when nothing moves:
    while searching, positions in fzf's list aren't ours to know, and the agent view keeps its own
    ranking."""
    from switchboard import roster

    if not item or os.environ.get("FZF_INPUT_STATE") == "enabled":
        return None
    if roster.drawn(folder)[0] == roster.AGENTS:
        return None
    found, current, compact, across = pickle.loads(Path(folder, SOURCE).read_bytes())
    where = order.server()
    moved = state.update(lambda saved: order.move(saved, found, tuple(item), step, where))
    if moved is None:
        return None
    groups = store(folder, order.apply(found, moved, where), current, compact, across)
    from switchboard import sidebar

    sidebar.settle(os.environ.get("TMUX_PANE", ""))
    return groups


def _toggled(saved: state.Saved, item: list[str], mine: list[list[str]]) -> state.Saved | None:
    """`saved` with `item`'s fold flipped, or None for no item. Until a fold is first saved, the
    folds start as `mine`, those of the list it's flipped in."""
    if not item:
        return None
    before = _saved_folds(saved) if FOLDS in saved else [each for each in mine if each]
    after = [each for each in before if each != item]
    return {**saved, FOLDS: after if len(after) < len(before) else [*after, item]}


def _saved_folds(saved: state.Saved) -> list[list[str]]:
    found = saved.get(FOLDS)
    if not isinstance(found, list):
        return []
    return [
        each for each in found if isinstance(each, list) and all(isinstance(x, str) for x in each)
    ]


def _shut(groups: Sequence[Group], saved: state.Saved) -> set[int]:
    """The folds of `groups` whose header's item `saved` has folded."""
    shut = {tuple(each) for each in _saved_folds(saved)}
    return {index for index, group in enumerate(groups) if tuple(group.get("item", ())) in shut}


def jump(folder: str, step: int) -> str:
    """`ctrl-d`, for `step` 1, or `ctrl-u`, for -1, as `landing` moves, else, while searching, the
    query's edits fzf gives them."""
    from switchboard import roster

    if os.environ.get("FZF_INPUT_STATE") == "enabled":
        return "delete-char" if step > 0 else "unix-line-discard"
    times = taken(folder)
    agents = roster.loaded(json.loads(Path(folder, AGENTS).read_text(encoding="utf-8")))
    panes = [line.split("\t")[1] for line in rows(folder).splitlines()]
    return landing(panes, {agent.pane: agent.state for agent in agents}, step, times)


def landing(panes: Sequence[str], states: Mapping[str, str], step: int, times: int = 1) -> str:
    """The fzf action that moves the cursor `times` lines on, in `step`'s direction, of those whose
    pane is an agent that isn't idle, or as far as there are any: `panes` is each line's in the
    list fzf shows, whose `$FZF_POS` the cursor is on."""
    at = os.environ.get("FZF_POS", "")
    if not at.isdecimal():
        return ""
    ahead = range(int(at) - 1 + step, len(panes) if step > 0 else -1, step)
    busy = [n for n in ahead if states.get(panes[n], ps.IDLE) != ps.IDLE]
    return f"pos({busy[min(times, len(busy)) - 1] + 1})" if busy else ""


def _change_header(hint: str) -> str:
    return f"+change-header:{_hints(hint)}" if hint else ""


def _hints(text: str) -> str:
    """fzf's header: the hints between blank rows."""
    return " \n" + "\n".join(sgr(MUTED, line) for line in text.split("\n")) + "\n "


def _header(caret: str, title: str, counts: Mapping[str, int], style: str = BOLD) -> str:
    shown = [(state, counts.get(state, 0)) for state in SUMMED]
    parts = [sgr(SGR[state], f"{n} {WORD[state]}") for state, n in shown if n]
    summary = "  " + sgr(LINE, " · ").join(parts) if parts else ""
    return f"{sgr(TEXT, caret)} {sgr(style, title)}{summary}"


def _worktree(row: Row, current: str, width: int, status_width: int, compact: bool = False) -> str:
    here = row.session.name == current
    state = row.state
    icon = sgr(SGR[state], ICON[state]) if state else ""
    status = _status(row) if status_width else ""
    column = sgr(DIM, status) + " " * (status_width - len(status)) if status else " " * status_width
    gap = "  " if status_width else ""
    text = _cut(_name(row), width) if compact else _name(row)
    name = sgr(BOLD if here else TEXT, text) + " " * (width - len(text))
    apart = APART if compact and icon else ""
    space = " " if compact else "  "
    return f"{sgr(LINE, '│')} {name}{gap}{column}{space}{apart}{icon}".rstrip()


def _status(row: Row) -> str:
    found = row.status
    if not found:
        return ""
    parts = (f"~{found.changed}" if found.changed else "", f"↑{found.ahead}" if found.ahead else "")
    return " ".join(filter(None, parts))


def _agent(agent: Pane, last: bool) -> str:
    tree = sgr(LINE, f"│ {'└' if last else '├'}")
    return f"{tree} {sgr(SGR[agent.state], ICON[agent.state])} {sgr(DIM, describe(agent))}"


def describe(agent: Pane) -> str:
    return f"{label(agent)} · win {agent.window} · {WORD[agent.state]}"


def label(agent: Pane) -> str:
    return "teammate" if agent.role == ps.TEAMMATE else agent.agent or ps.CLAUDE


def _cut(text: str, width: int) -> str:
    return text[: width - 1] + "…" if len(text) > width else text


def _name(row: Row) -> str:
    return row.worktree.branch if row.worktree else row.session.name


def _line(session: str, pane: str, group: int, display: str) -> str:
    return f"{session}\t{pane}\t{group}\t{display}"


def sgr(style: str, text: str) -> str:
    return f"\033[{theme.sgr(style)}m{text}{RESET}"


def command() -> list[str]:
    """switchboard itself, for tmux and fzf's bindings to call later: the script that's running,
    whose path an upgrade keeps, else this Python's module."""
    script = os.path.abspath(sys.argv[0])
    if os.path.basename(script) == "switchboard" and os.access(script, os.X_OK):
        return [script]
    return [sys.executable, "-m", "switchboard"]


def lasting(*args: str) -> str:
    """switchboard with `args`, as a shell command for tmux to keep and run later. By then a
    reinstall may have moved switchboard: it runs the one on PATH, else does nothing, rather than
    have tmux report `returned 127` each time."""
    itself = command()
    return (
        f"if [ -x {shlex.quote(itself[0])} ]; then {shlex.join([*itself, *args])}; "
        f"elif command -v switchboard >/dev/null; then {shlex.join(['switchboard', *args])}; fi"
    )


def cached(folder: str) -> tuple[list[Group], set[int]]:
    groups = json.loads(Path(folder, MODEL).read_text(encoding="utf-8"))
    try:
        folded = set(json.loads(Path(folder, FOLDED).read_text(encoding="utf-8")))
    except OSError:
        folded = set()
    return groups, folded
