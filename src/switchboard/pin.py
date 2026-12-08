"""Pinned sidebars: one in every window, which a new window gets as tmux makes it.

`--pin` turns on the global `@switchboard-pinned`, unless it's already set, as tmux-resurrect's
pre-restore hook sets it to `off` while it restores. Then it sets switchboard's hooks, in their own
slot of each hook's array, and opens a sidebar in every window without one.

A new window's hook is tmux commands only, so that tmux splits the window in the same pass that
makes it, before any client draws it, and the pane started in it never resizes. tmux's
`window-linked` covers `new-window`, `new-session` and `break-pane`, and also a window that
`link-window` or `move-window` brings, which keeps the sidebar it has. tmux doesn't expand formats
in a hook's `-t`, but runs the hook in the linked window.

A window that `prefix b` has closed the sidebar of has `@switchboard-sidebar-hidden`, and neither
the hook nor `--pin` opens one there. A window left with only sidebars, as when its last other pane
exits or is killed, closes.

A layout that `select-layout` gives a window also takes in its sidebar. When that moves or resizes
it, a hook breaks the sidebar out into a window of its own, lays out the rest again, and joins it
back down the left edge, all in tmux, with its fzf running. It joins before the window's first
other pane, so that it's first in the window's pane numbers too, as it is when it opens. tmux has
no hook after `next-layout` or `previous-layout`, but `select-layout -n` and `-p` do the same and
have this one.
"""

from __future__ import annotations

import os
import shlex
from pathlib import Path

from switchboard import picker, run, sidebar, tmux

PINNED, HIDDEN, ON = sidebar.PINNED, sidebar.HIDDEN, sidebar.ON
SLOT = 70
OPENS = f"window-linked[{SLOT}]"
TIDIES = {f"pane-exited[{SLOT}]": "#{hook_window}", f"after-kill-pane[{SLOT}]": "#{window_id}"}
KEEPS = f"after-select-layout[{SLOT}]"
SIDEBARS = f"#{{P:#{{?#{{{tmux.SIDEBAR}}},#{{pane_id}},}}}}"
# The first pane by number that isn't a sidebar.
FIRST = f"#{{s/ .*//:#{{P:#{{?#{{{tmux.SIDEBAR}}},,#{{pane_id}} }}}}}}"
MISPLACED = (
    f"#{{P:#{{?#{{{tmux.SIDEBAR}}},#{{?#{{&&:#{{pane_at_left}},#{{&&:#{{pane_at_top}},"
    f"#{{&&:#{{pane_at_bottom}},#{{==:#{{pane_width}},{sidebar.COLUMNS}}}}}}}}},,1}},}}}}"
)
WANTED = (
    f"#{{&&:#{{==:#{{{PINNED}}},{ON}}},"
    f"#{{&&:#{{!:#{{{HIDDEN}}}}},#{{!:#{{P:#{{{tmux.SIDEBAR}}}}}}}}}}}"
)
FIELDS = f"#{{window_id}}\t#{{pane_id}}\t#{{{tmux.SIDEBAR}}}\t#{{{HIDDEN}}}\t#{{window_layout}}"


def pin() -> None:
    _inside()
    run.tmux(("set-option", "-g", "-o", "-q", PINNED, ON))
    found = run.tmux(("show-options", "-gv", PINNED), ("list-panes", "-a", "-F", FIELDS))
    if found is None:
        raise picker.PickerError("can't pin the sidebar")
    state, *lines = found.splitlines()
    if state != ON:
        return
    run.tmux(*(("set-hook", "-g", name, command) for name, command in hooks().items()))
    windows: dict[str, list[list[str]]] = {}
    for line in lines:
        fields = (line.split("\t", 4) + [""] * 4)[:5]
        windows.setdefault(fields[0], []).append(fields)
    for panes in windows.values():
        if not any(tag for _, _, tag, _, _ in panes) and not panes[0][3]:
            sidebar.open_(panes[0][1], panes[0][4], focus=False)


def unpin() -> None:
    """Stops pinning, and closes every sidebar."""
    _inside()
    fields = f"#{{window_id}}\t#{{pane_id}}\t#{{{tmux.SIDEBAR}}}\t#{{{sidebar.LAYOUT}}}"
    found = run.tmux(
        ("set-option", "-g", "-u", PINNED),
        *(("set-hook", "-g", "-u", name) for name in hooks()),
        ("list-panes", "-a", "-F", fields),
    )
    if found is None:
        raise picker.PickerError("can't unpin the sidebar")
    windows: dict[str, list[tuple[str, str, str]]] = {}
    for line in found.splitlines():
        window, pane, tag, saved = (line.split("\t", 3) + [""] * 3)[:4]
        windows.setdefault(window, []).append((pane, tag, saved))
    for window, panes in windows.items():
        shown = ("set-option", "-w", "-u", "-q", "-t", window, HIDDEN)
        if any(tag for _, tag, _ in panes):
            sidebar.close(panes, [shown])
        else:
            run.tmux(shown)


def tidy(window: str) -> None:
    """Closes `window` when it holds only sidebars, while they're pinned."""
    if not window:
        return
    fields = f"#{{{PINNED}}}\t#{{{tmux.SIDEBAR}}}"
    found = run.output("tmux", "list-panes", "-t", window, "-F", fields)
    rows = [line.split("\t", 1) for line in (found or "").splitlines()]
    if rows and rows[0][0] == ON and all(len(row) == 2 and row[1] for row in rows):
        run.tmux(("kill-window", "-t", window))


def hooks() -> dict[str, str]:
    """Each hook's slot, and the tmux commands it runs."""
    split = (
        f"split-window -hbdf -l {sidebar.COLUMNS} -c {quoted(str(Path.home()))} "
        f"{quoted(shlex.join(sidebar.launch()))}"
    )
    tidy = shlex.join([*picker.command(), "__tidy"])
    # `run-shell -C` expands the formats in its commands, which a hook's own commands don't.
    rejoin = (
        f"break-pane -d -s {SIDEBARS} ; select-layout ; "
        f"join-pane -hbdf -l {sidebar.COLUMNS} -s {SIDEBARS} -t {FIRST}"
    )
    return {
        OPENS: f"if-shell -F {quoted(WANTED)} {quoted(split)}",
        KEEPS: f"if-shell -F {quoted(MISPLACED)} {quoted(f'run-shell -C {quoted(rejoin)}')}",
        **{name: f"run-shell -b {quoted(f'{tidy} {window}')}" for name, window in TIDIES.items()},
    }


def quoted(text: str) -> str:
    """`text` as one argument to tmux's command parser, which expands `$` and `~` outside single
    quotes, and in double quotes takes a backslash before `\\`, `"` and `$`."""
    escaped = text.replace("\\", "\\\\").replace('"', '\\"').replace("$", "\\$")
    return f'"{escaped}"'


def _inside() -> None:
    if not os.environ.get("TMUX"):
        raise picker.PickerError("the sidebar only runs inside tmux")
