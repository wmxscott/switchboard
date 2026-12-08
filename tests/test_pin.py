from __future__ import annotations

import shlex
import sys
from pathlib import Path

import pytest

from switchboard import cli, pin, sidebar

SELF = [sys.executable, "-m", "switchboard"]
PINNED, HIDDEN = "@switchboard-pinned", "@switchboard-sidebar-hidden"
LIST = "#{window_id}\t#{pane_id}\t#{@switchboard-sidebar}\t#{@switchboard-sidebar-hidden}"
LAUNCH = ["sh", "-c", f"{shlex.join([*SELF, 'sidebar'])}; exit"]


@pytest.fixture
def server(stubs, monkeypatch):
    monkeypatch.setenv("TMUX", "/tmp/stub,1,0")
    monkeypatch.delenv("TMUX_PANE", raising=False)
    return stubs


def windows(*rows: str) -> str:
    return "on\n" + "".join(f"{row}\n" for row in rows)


def test_pin_opens_a_sidebar_in_each_window_without_one_and_takes_no_focus(server, capsys):
    server.tmux.answer(
        "show-options",
        stdout=windows(
            "@1\t%1\t\t\tL1",
            "@1\t%2\t\t\tL1",
            "@2\t%3\t53122 k3y\t\tL2",
            "@2\t%4\t\t\tL2",
            "@3\t%5\t\ton\tL3",
            "@4\t%6\tstarting\t\tL4",
        ),
    )
    server.tmux.answer("split-window", stdout="%9\n")
    assert cli.main(["sidebar", "--pin"]) == 0
    assert capsys.readouterr() == ("", "")
    calls = server.tmux.calls()
    assert calls[:2] == [
        ["set-option", "-g", "-o", "-q", PINNED, "on"],
        [
            *("show-options", "-gv", PINNED, ";"),
            *("list-panes", "-a", "-F", f"{LIST}\t#{{window_layout}}"),
        ],
    ]
    hooks = calls[2]
    assert hooks[:4] == ["set-hook", "-g", "window-linked[70]", pin.hooks()["window-linked[70]"]]
    assert [arg for arg in hooks if arg.endswith("[70]")] == [
        "window-linked[70]",
        "after-select-layout[70]",
        "pane-exited[70]",
        "after-kill-pane[70]",
    ]
    split = ["split-window", "-hbdf", "-l", "32", "-P", "-F", "#{pane_id}", "-t", "%1"]
    assert calls[3:] == [
        [*split, "-c", str(Path.home()), *LAUNCH],
        [
            *("set-option", "-p", "-t", "%9", "@switchboard-layout", "L1", ";"),
            *("set-option", "-p", "-o", "-q", "-t", "%9", "@switchboard-sidebar", "starting"),
        ],
    ]


@pytest.mark.parametrize("state", ["off", ""])
def test_pin_does_nothing_more_while_a_restore_has_it_off(server, state):
    """tmux-resurrect's pre-restore hook sets it `off`, and `-o` leaves that alone."""
    server.tmux.answer("set-option", code=1, stderr="already set\n")
    server.tmux.answer("show-options", stdout=f"{state}\n@1\t%1\t\t\tL1\n")
    assert cli.main(["sidebar", "--pin"]) == 0
    assert [call[0] for call in server.tmux.calls()] == ["set-option", "show-options"]


def test_pin_reports_a_server_it_cant_read(server, capsys):
    server.tmux.answer("show-options", code=1)
    assert cli.main(["sidebar", "--pin"]) == 1
    assert capsys.readouterr().err == "switchboard: can't pin the sidebar\n"


@pytest.mark.parametrize("flag", ["--pin", "--unpin"])
def test_pinning_outside_tmux(stubs, capsys, flag):
    assert cli.main(["sidebar", flag]) == 1
    assert capsys.readouterr().err == "switchboard: the sidebar only runs inside tmux\n"
    assert stubs.tmux.calls() == []


@pytest.mark.parametrize("flags", [["--pin", "--unpin"], ["--pin", "--toggle"]])
def test_one_way_at_a_time(server, capsys, flags):
    with pytest.raises(SystemExit):
        cli.main(["sidebar", *flags])
    assert "not allowed with" in capsys.readouterr().err


def test_a_new_windows_hook_splits_it_in_tmux_itself_when_it_wants_a_sidebar():
    """Its arguments, as tmux's parser takes them apart, which `shlex` matches for these."""
    command = shlex.split(pin.hooks()["window-linked[70]"])
    assert command[:2] == ["if-shell", "-F"]
    assert command[2] == (
        "#{&&:#{==:#{@switchboard-pinned},on},"
        "#{&&:#{!:#{@switchboard-sidebar-hidden}},#{!:#{P:#{@switchboard-sidebar}}}}}"
    )
    split = shlex.split(command[3])
    assert split[:6] == ["split-window", "-hbdf", "-l", "32", "-c", str(Path.home())]
    assert shlex.split(split[6]) == LAUNCH
    assert len(command) == 4 and len(split) == 7


def test_a_layout_that_moves_a_sidebar_has_it_broken_out_and_joined_back_on_the_left():
    command = shlex.split(pin.hooks()["after-select-layout[70]"])
    assert command[:2] == ["if-shell", "-F"]
    assert command[2] == (
        "#{P:#{?#{@switchboard-sidebar},#{?#{&&:#{pane_at_left},#{&&:#{pane_at_top},"
        "#{&&:#{pane_at_bottom},#{==:#{pane_width},32}}}},,1},}}"
    )
    found = "#{P:#{?#{@switchboard-sidebar},#{pane_id},}}"
    first = "#{s/ .*//:#{P:#{?#{@switchboard-sidebar},,#{pane_id} }}}"
    assert shlex.split(command[3]) == [
        "run-shell",
        "-C",
        f"break-pane -d -s {found} ; select-layout ; join-pane -hbdf -l 32 -s {found} -t {first}",
    ]
    assert len(command) == 4


@pytest.mark.parametrize(
    ("name", "window"),
    [("pane-exited[70]", "#{hook_window}"), ("after-kill-pane[70]", "#{window_id}")],
)
def test_a_pane_going_asks_to_tidy_its_window(name, window):
    command = shlex.split(pin.hooks()[name])
    assert command[:2] == ["run-shell", "-b"]
    assert shlex.split(command[2]) == [*SELF, "__tidy", window]


@pytest.mark.parametrize(
    "text", ["plain", 'a "quoted" $HOME', "back\\slash", "it's", "#{P:#{x}}", "~/x; y"]
)
def test_quoted_is_one_argument(text):
    assert unquoted(pin.quoted(text)) == text


def unquoted(word: str) -> str:
    """One double-quoted word, as tmux's parser reads it: a backslash keeps the next character."""
    assert word[0] == word[-1] == '"'
    out, chars = [], iter(word[1:-1])
    for char in chars:
        if char == '"':
            raise AssertionError(f"an unescaped quote ends the word early: {word}")
        out.append(next(chars) if char == "\\" else char)
    return "".join(out)


@pytest.mark.parametrize(
    ("listed", "killed"),
    [
        ("on\t53122 k3y\non\tstarting\n", True),
        ("on\t53122 k3y\non\t\n", False),
        ("off\t53122 k3y\n", False),
        ("\t53122 k3y\n", False),
        ("", False),
    ],
)
def test_tidy_closes_a_window_of_only_sidebars_while_pinned(stubs, listed, killed):
    stubs.tmux.answer("list-panes", stdout=listed)
    assert cli.main(["__tidy", "@3"]) == 0
    fields = "#{@switchboard-pinned}\t#{@switchboard-sidebar}"
    kill = [["kill-window", "-t", "@3"]] if killed else []
    assert stubs.tmux.calls() == [["list-panes", "-t", "@3", "-F", fields], *kill]


def test_tidy_without_a_window_does_nothing(stubs):
    assert cli.main(["__tidy"]) == 0
    assert stubs.tmux.calls() == []


def test_unpin_drops_the_hooks_and_closes_every_sidebar(server, capsys):
    server.tmux.answer("set-option", stdout="@1\t%1\t53122 k3y\t\n@1\t%2\t\t\n@2\t%3\t\t\n")
    assert cli.main(["sidebar", "--unpin"]) == 0
    assert capsys.readouterr() == ("", "")
    fields = "#{window_id}\t#{pane_id}\t#{@switchboard-sidebar}\t#{@switchboard-layout}"
    unset = [*(arg for name in pin.hooks() for arg in ("set-hook", "-g", "-u", name, ";"))]
    assert server.tmux.calls() == [
        ["set-option", "-g", "-u", PINNED, ";", *unset, "list-panes", "-a", "-F", fields],
        [
            *("set-option", "-w", "-u", "-q", "-t", "@1", HIDDEN, ";"),
            *("kill-pane", "-t", "%1", ";", "display-message", "-p", "-t", "%2"),
            "#{window_layout}",
        ],
        ["set-option", "-w", "-u", "-q", "-t", "@2", HIDDEN],
    ]


TOGGLE = [
    "list-panes",
    "-F",
    "#{pane_id}\t#{@switchboard-sidebar}\t#{@switchboard-layout}\t#{window_layout}"
    "\t#{@switchboard-pinned}",
    "-t",
    "%5",
]


@pytest.fixture
def pane(server, monkeypatch):
    monkeypatch.setenv("TMUX_PANE", "%5")
    return server


def test_closing_a_pinned_sidebar_leaves_its_window_bare(pane):
    pane.tmux.answer("list-panes", stdout="%3\t53122 k3y\t\tL\ton\n%5\t\t\tL\ton\n")
    assert cli.main(["sidebar", "--toggle"]) == 0
    assert pane.tmux.calls() == [
        TOGGLE,
        [
            *("set-option", "-w", "-t", "%5", HIDDEN, "on", ";"),
            *("kill-pane", "-t", "%3", ";", "display-message", "-p", "-t", "%5"),
            "#{window_layout}",
        ],
    ]


def test_opening_one_in_a_bare_pinned_window_pins_it_again(pane):
    pane.tmux.answer("list-panes", stdout="%5\t\t\tL\ton\n")
    pane.tmux.answer("split-window", stdout="%8\n")
    assert cli.main(["sidebar", "--toggle"]) == 0
    assert pane.tmux.calls()[2] == [
        *("set-option", "-p", "-t", "%8", "@switchboard-layout", "L", ";"),
        *("set-option", "-p", "-o", "-q", "-t", "%8", "@switchboard-sidebar", "starting", ";"),
        *("set-option", "-w", "-u", "-t", "%5", HIDDEN),
    ]
    assert pane.tmux.calls()[1][1] == "-hbf"


def test_the_sidebar_opens_with_the_same_command_either_way():
    assert sidebar.launch() == tuple(LAUNCH)
