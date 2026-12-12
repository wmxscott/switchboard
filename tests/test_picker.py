"""The picker, against the stub tmux and fzf."""

from __future__ import annotations

import dataclasses
import itertools
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from switchboard import cli, model, picker, preview, roster
from switchboard.git import Status, Worktree
from switchboard.model import Model, Repo, Row
from switchboard.projects import Group, Label
from switchboard.tmux import Pane, Session

CLIENT = "/dev/ttys001"
HELD = "j,k,J,K,g,G,/,q,[,],0,1,2,3,4,5,6,7,8,9"
KEYS = picker.keys("/f")
DOT, FILL, OPEN, SHUT, HERE = "\ueabc", "\uf111", "\uf0d7", "\uf0da", "\uf192"
TEXT, SUBTEXT, OVERLAY = "38;2;202;211;245", "38;2;165;173;203", "38;2;128;135;162"
RED, GREEN, PEACH = "38;2;237;135;150", "38;2;166;218;149", "38;2;245;169;127"
BAND = "\x1b[48;2;54;58;79m"
HINTS = "[/] view · j/k move · J/K reorder · / search · tab fold · ↵ switch · q/esc close"
SEARCH_HINTS = "↑/↓ move · tab fold · ↵ switch · esc back"


@pytest.fixture(autouse=True)
def dark(monkeypatch):
    monkeypatch.setenv("SWITCHBOARD_THEME", "dark")


def esc(code: str, text: str) -> str:
    return f"\x1b[{code}m{text}\x1b[0m"


def banded(*parts: str) -> str:
    """`parts` on the current session's band, which each reset sets again."""
    inner = "".join(f"{part}{BAND}" if part.endswith("\x1b[0m") else part for part in parts)
    return f"{BAND}{inner}\x1b[0m"


def header(hints: str) -> str:
    return f" \n{esc('2;38;2;110;115;141', hints)}\n "


def worktree(name: str, branch: str, repo: str, *agents: tuple) -> Row:
    panes = tuple(Pane(name, window, f"%{window}", "claude", *state) for window, *state in agents)
    return Row(Session(name, "", f"/src/{name}"), Worktree(f"/src/{name}", branch, repo), panes)


def fixture() -> Model:
    gadget = Repo(
        "/g/.git", "gadget", "main", (worktree("gadget", "main", "/g", (3, "lead", "done")),)
    )
    widget = Repo(
        "/w/.bare",
        "widget",
        "main",
        (
            worktree(
                "w/main", "main", "/w", (1, "lead", "working", ("lead",)), (2, "teammate", "idle")
            ),
            worktree("w/feat/x", "feat/x", "/w", (1, "lead", "working")),
            worktree("w/zed", "zed", "/w"),
        ),
        Label("W", "tools/widget"),
    )
    other = (
        Row(
            Session("scratch", "", "/tmp"),
            None,
            (Pane("scratch", 4, "%9", "claude", "lead", "idle"),),
        ),
        Row(Session("home", "", "/home"), None),
    )
    return Model((gadget, widget), other)


RENDERED = [
    ("", "", "0", f"{OPEN} gadget  1 done"),
    ("gadget", "%3", "0", f"│ main     {FILL}"),
    ("gadget", "%3", "0", f"│ └ {FILL} claude · win 3 · done"),
    ("", "", "1", f"{OPEN} W tools/widget  1 needs you · 1 working"),
    ("w/main", "%1", "1", f"│ main     {FILL}"),
    ("w/main", "%1", "1", f"│ ├ {FILL} claude · win 1 · needs you"),
    ("w/main", "%2", "1", f"│ └ {DOT} teammate · win 2 · idle"),
    ("w/feat/x", "%1", "1", f"│ feat/x   {FILL}"),
    ("w/feat/x", "%1", "1", f"│ └ {FILL} claude · win 1 · working"),
    ("w/zed", "", "1", "│ zed"),
    ("", "", "2", f"{OPEN} other"),
    ("scratch", "%9", "2", f"│ scratch  {DOT}"),
    ("scratch", "%9", "2", f"│ └ {DOT} claude · win 4 · idle"),
    ("home", "", "2", "│ home"),
]


# As the picker shows them 100 columns wide: the current session's band reaches the preview.
WIDE = [*RENDERED[:4], (*RENDERED[4][:3], RENDERED[4][3].ljust(36)), *RENDERED[5:]]


def plain(text: str) -> str:
    return re.sub(r"\x1b\[[0-9;]*m", "", text)


def fields(lines) -> list[tuple[str, ...]]:
    return [tuple(plain(line).split("\t")) for line in lines]


def line_of(session: str, n: int = 0) -> str:
    """What fzf prints for `session`'s worktree line, or its `n`th agent's."""
    found = [
        line
        for line in picker.lines(picker.render(fixture(), "w/main"))
        if line.startswith(f"{session}\t")
    ]
    return plain(found[n]) + "\n"


def bindings(args: list[str]) -> dict[str, str]:
    found = {}
    for flag, value in itertools.pairwise(args):
        if flag == "--bind":
            key, _, action = value.partition(":")
            found[key] = action
    return found


def sh(command: str) -> str:
    result = subprocess.run(["sh", "-c", command], capture_output=True, text=True, timeout=30)
    assert result.stderr == ""
    return result.stdout


def switches(stubs) -> list[list[str]]:
    return [call for call in stubs.tmux.calls() if call[0] == "switch-client"]


@pytest.fixture
def picking(stubs, monkeypatch, tmp_path):
    """Inside tmux on `w/main`, 100 columns wide, with fzf 0.59 and the fixture model."""
    monkeypatch.setenv("TMUX", "/tmp/stub,1,0")
    monkeypatch.setenv("COLUMNS", "100")
    monkeypatch.setattr(model, "load", fixture)
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    stubs.tmux.answer("display-message", stdout=f"{CLIENT}\tw/main\n")
    stubs.fzf.reply("0.59.0\n")
    return stubs


def picked(stubs) -> dict:
    version, call = stubs.fzf.calls()
    assert version["args"] == ["--version"]
    return call


def test_rows_by_repo_with_agents_and_other():
    groups = picker.render(fixture(), "w/main")
    assert fields(picker.lines(groups)) == RENDERED
    assert picker.cursor(groups, "w/main") == 5
    assert picker.cursor(groups, "gone") is None


@pytest.mark.parametrize(
    ("role", "agent", "who"),
    [("lead", "pi", "pi"), ("lead", "", "claude"), ("teammate", "codex", "teammate")],
)
def test_an_agent_row_names_its_agent(role, agent, who):
    pane = Pane("s", 2, "%2", "node", role, "working", agent=agent)
    assert picker.describe(pane) == f"{who} · win 2 · working"


def test_row_colours():
    lines = [line.split("\t")[3] for line in picker.lines(picker.render(fixture(), "w/main"))]
    assert lines[0].startswith(f"{esc(TEXT, OPEN)} {esc(f'1;{TEXT}', 'gadget')}")
    assert esc(GREEN, "1 done") in lines[0]
    assert esc(RED, "1 needs you") + esc(OVERLAY, " · ") + esc(PEACH, "1 working") in lines[3]
    assert lines[4] == banded(
        esc(OVERLAY, "│"), " ", esc(f"1;{TEXT}", "main"), "     ", esc(RED, FILL)
    )
    assert lines[9] == f"{esc(OVERLAY, '│')} {esc(TEXT, 'zed')}"
    assert lines[1].endswith(esc(GREEN, FILL))
    assert lines[7].endswith(esc(PEACH, FILL))
    assert lines[11].endswith(esc(GREEN, DOT))
    tree, words = esc(OVERLAY, "│ ├"), esc(SUBTEXT, "claude · win 1 · needs you")
    assert lines[5] == f"{tree} {esc(RED, FILL)} {words}"
    tree, words = esc(OVERLAY, "│ └"), esc(SUBTEXT, "teammate · win 2 · idle")
    assert lines[6] == f"{tree} {esc(GREEN, DOT)} {words}"
    assert lines[8].startswith(f"{tree} {esc(PEACH, FILL)} ")


def test_only_the_current_session_s_row_wears_the_band():
    shown = [line.split("\t")[3] for line in picker.lines(picker.render(fixture(), "w/main"))]
    assert [n for n, line in enumerate(shown) if BAND in line] == [4]
    assert not [line for line in picker.lines(picker.render(fixture(), "")) if BAND in line]


def test_the_band_fills_the_list_s_width():
    shown = list(picker.lines(picker.render(fixture(), "w/main", across=30)))
    assert fields(shown)[4][3] == f"│ main     {FILL}" + " " * 17
    assert shown[4].endswith(f"{BAND}{' ' * 17}\x1b[0m")
    assert fields(shown)[9][3] == "│ zed"


def test_the_band_counts_a_wide_character_as_two_columns():
    found = Model((Repo("/w", "w", "main", (worktree("w/jp", "feat/日本", "/w"),)),))
    shown = list(picker.lines(picker.render(found, "w/jp", across=20)))
    assert picker.columns(plain(shown[1].split("\t")[3])) == 19


def test_a_band_too_wide_for_the_list_stays_as_it_is():
    shown = list(picker.lines(picker.render(fixture(), "w/main", across=5)))
    assert fields(shown)[4][3] == f"│ main     {FILL}"


@pytest.mark.parametrize(("columns", "width"), [(100, 37), (81, 30), (57, 20), (160, 61)])
def test_the_list_s_width_is_what_the_preview_leaves(monkeypatch, columns, width):
    """fzf gives its preview 60% of the columns, rounded down, and keeps 3 of the rest."""
    monkeypatch.setenv("COLUMNS", str(columns))
    assert picker.list_width() == width


def test_the_cursor_wears_the_current_session_s_band(picking, monkeypatch):
    """So that no gap shows when the cursor sits on the current session's row."""
    monkeypatch.setenv("SWITCHBOARD_THEME", "light")
    picking.fzf.reply(code=130)
    cli.main([])
    assert "--color=bg+:#ccd0da" in picked(picking)["args"]


def test_no_row_is_faint():
    """fzf's current-line background swallows faint text: a highlighted row would look blank."""
    for line in picker.lines(picker.render(fixture(), "w/main")):
        assert "\x1b[2;" not in line


def test_glyphs_are_written_as_escapes():
    for path in Path(picker.__file__).parent.rglob("*.py"):
        assert not re.search("[\ue000-\uf8ff]", path.read_text(encoding="utf-8")), path


def test_light_theme_rows(monkeypatch):
    monkeypatch.setenv("SWITCHBOARD_THEME", "light")
    lines = [line.split("\t")[3] for line in picker.lines(picker.render(fixture(), "w/main"))]
    assert lines[4].startswith("\x1b[48;2;204;208;218m")
    assert esc("38;2;210;15;57", FILL) in lines[4]
    assert lines[7].endswith(esc("38;2;254;100;11", FILL))
    assert esc("38;2;108;111;133", "claude · win 1 · working") in lines[8]


def test_long_names_stop_aligning_the_icons():
    long = "feat/" + "x" * 50
    found = Model(
        (Repo("/w", "w", "main", (worktree("w/long", long, "/w", (1, "lead", "done")),)),)
    )
    assert fields(picker.lines(picker.render(found, "")))[1][3] == f"│ {long}  {FILL}"


def test_git_status_sits_dim_between_the_branch_and_the_icon():
    rows = [
        worktree("w/main", "main", "/w", (1, "lead", "done")),
        worktree("w/feat", "feat/x", "/w"),
        worktree("w/zed", "zed", "/w", (1, "lead", "idle")),
        worktree("w/slow", "slow", "/w", (1, "lead", "working")),
    ]
    statuses = (Status(2, 13), Status(0, 1), Status(0, 0), None)
    rows = [dataclasses.replace(row, status=s) for row, s in zip(rows, statuses, strict=True)]
    lines = [
        line.split("\t")[3]
        for line in picker.lines(picker.render(Model((Repo("/w", "w", "main", tuple(rows)),)), ""))
    ]
    assert [plain(line) for line in lines if "claude" not in line] == [
        f"{OPEN} w  1 done · 1 working",
        f"│ main    ~2 ↑13  {FILL}",
        "│ feat/x  ↑1",
        f"│ zed             {DOT}",
        f"│ slow            {FILL}",
    ]
    assert esc(SUBTEXT, "~2 ↑13") in lines[1]
    assert esc(SUBTEXT, "↑1") in lines[3]


def test_keys(picking):
    stubs = picking
    stubs.fzf.reply(code=130)
    assert cli.main([]) == 130
    call = picked(stubs)
    args = call["args"]
    assert "--no-input" in args
    assert "--read0" not in args
    assert "--no-sort" in args
    assert "--delimiter=\t" in args
    assert "--with-nth=4" in args
    assert "--with-shell=sh -c" in args
    assert "--prompt=> " in args
    assert f"--header={header(HINTS)}" in args
    assert "--preview-window=right,60%,border-left,noinfo" in args
    assert "--highlight-line" not in args
    assert [arg for arg in args if arg.startswith("--color")] == ["--color=bg+:#363a4f"]
    keys = bindings(args)
    command = shlex.split(keys["tab"].removeprefix("transform:"))
    assert args[args.index(picker.keys(command[4])) - 1] == "--bind"
    assert keys["/"] == (
        f"show-input+clear-query+unbind({HELD})+change-header:{header(SEARCH_HINTS)}"
    )
    assert keys["enter"] == "transform:[ -n {1} ] && echo accept"
    assert keys["load"] == "pos(5)+unbind(load)"
    command = shlex.split(keys["tab"].removeprefix("transform:"))
    assert command[:4] == [sys.executable, "-m", "switchboard", "__fold"]
    assert command[5] == "{3}"
    command = shlex.split(keys["[,]"].removeprefix("transform:"))
    assert command[:4] == [sys.executable, "-m", "switchboard", "__view"]
    assert len(command) == 5
    assert fields(call["stdin"].splitlines()) == WIDE


AGENT_LINES = [
    ("w/main", "%1", "agent", f"{HERE} {FILL} w/main · claude    needs you"),
    ("gadget", "%3", "agent", f"  {FILL} gadget · claude    done"),
    ("w/feat/x", "%1", "agent", f"  {FILL} w/feat/x · claude  working"),
    ("scratch", "%9", "agent", f"  {DOT} scratch · claude   idle"),
    ("w/main", "%2", "agent", f"{HERE} {DOT} w/main · teammate  idle"),
]


def test_the_picker_opens_in_the_remembered_agent_view_on_its_top_row(picking):
    stubs = picking
    stubs.tmux.answer("show-options -gqv @switchboard-view", stdout="agents\n")
    stubs.fzf.reply(code=130)
    assert cli.main([]) == 130
    call = picked(stubs)
    assert fields(call["stdin"].splitlines()) == AGENT_LINES
    assert "load" not in bindings(call["args"])


def test_the_picker_opens_in_the_tree_without_a_remembered_view(picking):
    stubs = picking
    stubs.fzf.reply(code=130)
    assert cli.main([]) == 130
    assert ["show-options", "-gqv", "@switchboard-view"] in stubs.tmux.calls()
    assert fields(picked(stubs)["stdin"].splitlines()) == WIDE


def test_enter_on_an_agent_line_lands_on_its_pane(picking):
    stubs = picking
    stubs.tmux.answer("show-options -gqv @switchboard-view", stdout="agents\n")
    stubs.fzf.reply("gadget\t%3\tagent\tdone\n")
    assert cli.main([]) == 0
    assert switches(stubs) == [["switch-client", "-c", CLIENT, "-t", "%3"]]


def test_the_theme_is_found_once_and_passed_to_fzf(picking, monkeypatch):
    """The preview runs under fzf, so it reads the picker's theme rather than finding its own. The
    user's `SWITCHBOARD_THEME` stays theirs: a stale one would pin every later picker."""
    stubs = picking
    monkeypatch.delenv("SWITCHBOARD_THEME")
    trigger = Path(os.environ["XDG_DATA_HOME"], "theme-monitor", "theme-change.trigger")
    trigger.parent.mkdir(parents=True)
    trigger.write_text("light\n")
    stubs.fzf.reply(code=130)
    cli.main([])
    assert os.environ["SWITCHBOARD_PICKED_THEME"] == "light"
    assert "SWITCHBOARD_THEME" not in os.environ
    assert esc("38;2;210;15;57", FILL) in picked(stubs)["stdin"]


def test_no_cursor_binding_without_the_current_session(picking):
    stubs = picking
    stubs.tmux.answer("display-message", stdout=f"{CLIENT}\tgone\n")
    stubs.fzf.reply(code=130)
    cli.main([])
    assert "load" not in bindings(picked(stubs)["args"])


@pytest.mark.parametrize(
    ("state", "out"),
    [
        ("enabled", f"search()+hide-input+rebind({HELD})+change-header:{header(HINTS)}"),
        ("hidden", "abort\n"),
    ],
)
def test_esc_leaves_a_search_else_closes(monkeypatch, state, out):
    esc_key = bindings(picker.fzf_args("/f", None))["esc"].removeprefix("transform:")
    monkeypatch.setenv("FZF_INPUT_STATE", state)
    assert sh(esc_key) == out


def test_empty_hints_leave_no_header_rows():
    args = picker.list_args("/f", None, KEYS, ("", ""), "abort")
    assert not [arg for arg in args if arg.startswith("--header") or "change-header" in arg]
    assert bindings(args)["/"] == f"show-input+clear-query+unbind({HELD})"
    assert picker.back("") == f"search()+hide-input+rebind({HELD})"


def test_slash_clears_the_query_once_the_input_shows():
    """fzf drops any change to the query made while its input is hidden: before `show-input`, or
    in Esc's transform, which ends with `hide-input`."""
    actions = picker.SEARCH_KEYS.split("+")
    assert actions.index("show-input") < actions.index("clear-query")


@pytest.mark.parametrize(("session", "out"), [("w/main", "accept\n"), ("", "")])
def test_enter_accepts_rows_but_not_headers(session, out):
    enter = bindings(picker.fzf_args("/f", None))["enter"].removeprefix("transform:")
    assert sh(enter.replace("{1}", shlex.quote(session))) == out


def test_enter_on_a_worktree_lands_the_pinned_client_on_its_agents_pane(picking, capsys):
    stubs = picking
    stubs.fzf.reply(line_of("gadget"))
    assert cli.main([]) == 0
    assert switches(stubs) == [["switch-client", "-c", CLIENT, "-t", "%3"]]
    assert capsys.readouterr() == ("", "")


def test_enter_on_a_worktree_without_agents_switches_to_its_session(picking):
    stubs = picking
    stubs.fzf.reply(line_of("w/zed"))
    assert cli.main([]) == 0
    assert switches(stubs) == [["switch-client", "-c", CLIENT, "-t", "=w/zed"]]


def test_enter_on_an_agent_row_lands_on_its_pane(picking):
    stubs = picking
    stubs.fzf.reply(line_of("w/main", 2))
    assert line_of("w/main", 2).startswith(f"w/main\t%2\t1\t│ └ {DOT} teammate")
    assert cli.main([]) == 0
    assert switches(stubs) == [["switch-client", "-c", CLIENT, "-t", "%2"]]


def test_a_pane_gone_since_the_list_was_drawn_falls_back_to_its_session(picking, capsys):
    stubs = picking
    stubs.fzf.reply(line_of("gadget"))
    stubs.tmux.answer(f"switch-client -c {CLIENT} -t %3", code=1, stderr="can't find pane: %3\n")
    assert cli.main([]) == 0
    assert switches(stubs) == [
        ["switch-client", "-c", CLIENT, "-t", "%3"],
        ["switch-client", "-c", CLIENT, "-t", "=gadget"],
    ]
    assert capsys.readouterr() == ("", "")


def test_a_session_lands_on_its_most_urgent_agent_then_its_lead():
    agents = (
        (0, "teammate", "working", ("a1",)),
        (1, "lead", "done"),
        (2, "lead", "idle", ("lead",)),
    )
    found = Model((Repo("/w", "w", "main", (worktree("w/a", "main", "/w", *agents),)),))
    for compact in (False, True):
        worktree_line = list(picker.lines(picker.render(found, "", compact)))[1]
        assert worktree_line.split("\t")[:2] == ["w/a", "%2"]


def test_esc_exits_130_and_switches_nothing(picking):
    stubs = picking
    stubs.fzf.reply(code=130)
    assert cli.main([]) == 130
    assert switches(stubs) == []


@pytest.mark.parametrize(("stdout", "code"), [(f"\t\t1\t{OPEN} W tools/widget\n", 0), ("", 1)])
def test_a_line_without_a_session_switches_nothing(picking, stdout, code):
    stubs = picking
    stubs.fzf.reply(stdout, code=code)
    assert cli.main([]) == 0
    assert switches(stubs) == []


def test_the_temporary_folder_is_removed(picking, tmp_path):
    stubs = picking
    stubs.fzf.reply(code=130)
    cli.main([])
    command = shlex.split(bindings(picked(stubs)["args"])["tab"].removeprefix("transform:"))
    assert command[4].startswith(str(tmp_path / "switchboard-"))
    assert not list(tmp_path.glob("switchboard-*"))


@pytest.mark.parametrize(
    ("answer", "message", "tried"),
    [
        ({"code": 2}, "fzf exited with status 2", 0),
        ({"stdout": "w/zed\t\t1\t│ zed\n"}, "can't switch to w/zed", 1),
        ({"stdout": "gadget\t%3\t0\t│ main\n"}, "can't switch to gadget", 2),
    ],
)
def test_failures(picking, capsys, answer, message, tried):
    stubs = picking
    stubs.fzf.reply(answer.get("stdout", ""), code=answer.get("code", 0))
    stubs.tmux.answer("switch-client", code=1, stderr="can't find session\n")
    assert cli.main([]) == 1
    assert capsys.readouterr().err == f"switchboard: {message}\n"
    assert len(switches(stubs)) == tried


def test_no_client(picking, capsys):
    stubs = picking
    stubs.tmux.answer("display-message", code=1, stderr="no current client\n")
    assert cli.main([]) == 1
    assert capsys.readouterr().err == "switchboard: can't find the tmux client to switch\n"
    assert [call["args"] for call in stubs.fzf.calls()] == [["--version"]]


@pytest.mark.parametrize(
    ("reply", "found"),
    [
        ({"stdout": "0.58.1 (brew)\n"}, "0.58.1"),
        ({"stdout": "0.9.0\n"}, "0.9.0"),
        ({"stdout": "devel\n"}, "devel"),
        ({"stdout": ""}, "none"),
        ({"code": 127}, "none"),
    ],
)
def test_fzf_too_old_or_missing(stubs, monkeypatch, capsys, reply, found):
    monkeypatch.setenv("TMUX", "/tmp/stub,1,0")
    stubs.fzf.reply(reply.get("stdout", ""), code=reply.get("code", 0))
    assert cli.main([]) == 1
    assert (
        capsys.readouterr().err
        == f"switchboard: the picker needs fzf 0.59 or newer; found {found}\n"
    )
    assert stubs.tmux.calls() == []


@pytest.mark.parametrize("version", ["0.59.0", "0.75.0 (Homebrew)", "0.60.0-devel", "1.0.0"])
def test_fzf_new_enough(stubs, version):
    stubs.fzf.reply(f"{version}\n")
    assert picker.fzf_problem() is None


def test_outside_tmux(stubs, capsys):
    assert cli.main([]) == 1
    assert capsys.readouterr() == ("", "switchboard: the picker only runs inside tmux\n")
    assert stubs.tmux.calls() == []
    assert stubs.fzf.calls() == []


@pytest.fixture
def cache(tmp_path, monkeypatch):
    monkeypatch.delenv("FZF_QUERY", raising=False)
    monkeypatch.delenv("FZF_INPUT_STATE", raising=False)
    folder = tmp_path / "cache"
    folder.mkdir()
    (folder / picker.MODEL).write_text(json.dumps(picker.render(fixture(), "w/main")))
    return str(folder)


def test_tab_folds_and_keeps_the_cursor_on_the_header(cache):
    rows = f"reload:{shlex.join([sys.executable, '-m', 'switchboard', '__rows', cache])}"
    assert picker.fold(cache, "1") == f"pos(4)+{rows}"
    assert fields(picker.rows(cache).splitlines()) == [
        *RENDERED[:3],
        ("", "", "1", f"{SHUT} W tools/widget  1 needs you · 1 working"),
        *RENDERED[10:],
    ]
    assert picker.fold(cache, "0") == f"pos(1)+{rows}"
    assert picker.fold(cache, "2") == f"pos(3)+{rows}"
    assert fields(picker.rows(cache).splitlines()) == [
        ("", "", "0", f"{SHUT} gadget  1 done"),
        ("", "", "1", f"{SHUT} W tools/widget  1 needs you · 1 working"),
        ("", "", "2", f"{SHUT} other"),
    ]
    picker.fold(cache, "0")
    assert picker.fold(cache, "1") == f"pos(4)+{rows}"
    assert fields(picker.rows(cache).splitlines()) == [
        *RENDERED[:10],
        ("", "", "2", f"{SHUT} other"),
    ]


@pytest.fixture
def views(cache, stubs, monkeypatch):
    """The cache with the agent view's entries, drawn in the tree for `w/main`."""
    from switchboard import roster

    entries = roster.entries(fixture(), "w/main")
    (Path(cache) / picker.AGENTS).write_text(json.dumps(roster.saved(entries)))
    roster.keep(cache, "tree", "w/main")
    return cache


def test_brackets_switch_to_the_agent_view_on_its_top_row_and_back(views, stubs):
    rows = f"reload:{shlex.join([sys.executable, '-m', 'switchboard', '__rows', views])}"
    assert picker.view(views) == f"pos(1)+{rows}"
    assert fields(picker.rows(views).splitlines()) == AGENT_LINES
    assert stubs.tmux.calls()[0][:5] == ["set-option", "-g", "@switchboard-view", "agents", ";"]
    assert picker.view(views) == f"pos(5)+{rows}"
    assert fields(picker.rows(views).splitlines()) == RENDERED


def test_back_in_the_tree_the_cursor_finds_the_current_session_past_folds(views, stubs):
    picker.fold(views, "0")
    picker.view(views)
    assert picker.view(views).startswith("pos(3)+reload:")


def test_tab_in_the_agent_view_folds_nothing(views, stubs):
    picker.view(views)
    assert picker.fold(views, "agent") == ""


def test_the_view_binding_runs_through_the_hidden_commands(views, stubs):
    key = bindings(picker.fzf_args(views, None))["[,]"].removeprefix("transform:")
    position, _, reload = sh(key).strip().partition("+reload:")
    assert position == "pos(1)"
    assert fields(sh(reload).splitlines()) == AGENT_LINES


def grouped() -> Model:
    """The fixture with widget in the `tools` group, and a second tools repo."""
    found = fixture()
    gadget, widget = found.repos
    tools = Group("tools", "T")
    widget = dataclasses.replace(widget, label=Label("W", "widget", tools))
    sprocket = Repo(
        "/s/.git", "sprocket", "main", (worktree("s", "main", "/s"),), Label("", "sprocket", tools)
    )
    return Model((widget, sprocket, gadget), found.other)


TOOLS = "T tools  1 needs you · 1 working"
WIDGET_ROWS = [(s, p, "1", d) for s, p, _, d in RENDERED[4:10]]
GROUPED = [
    ("", "", "0", f"{OPEN} {TOOLS} " + "─" * (picker.WIDTH - len(TOOLS) - 3)),
    ("", "", "1", f"  {OPEN} W widget  1 needs you · 1 working"),
    *[(s, p, g, f"  {d}") for s, p, g, d in WIDGET_ROWS],
    ("", "", "2", f"  {OPEN} sprocket"),
    ("s", "", "2", "  │ main"),
    ("", "", "3", f"{OPEN} gadget  1 done"),
    *[(s, p, "3", d) for s, p, _, d in RENDERED[1:3]],
    ("", "", "4", f"{OPEN} other"),
    *[(s, p, "4", d) for s, p, _, d in RENDERED[11:]],
]


def test_a_groups_repos_sit_indented_under_its_divider():
    groups = picker.render(grouped(), "w/main")
    assert fields(picker.lines(groups)) == GROUPED
    assert [group.get("parent") for group in groups] == [None, 0, 0, None, None]
    assert [group["title"] for group in groups] == [
        "tools/",
        "tools/widget",
        "tools/sprocket",
        "gadget",
        "other",
    ]


def test_a_band_in_a_group_covers_the_indent_too():
    shown = list(picker.lines(picker.render(grouped(), "w/main", across=30)))
    (row,) = [line for line in shown if BAND in line]
    assert row.split("\t")[3].startswith(f"{BAND}  ")
    assert len(plain(row.split("\t")[3])) == 29


def test_a_group_headers_preview_keeps_the_band_on_its_repos_rows(tmp_path):
    (tmp_path / picker.MODEL).write_text(json.dumps(picker.render(grouped(), "w/main", across=30)))
    (row,) = [line for line in preview.header(str(tmp_path), "0").splitlines() if BAND in line]
    assert row.startswith(f"{BAND}{esc(OVERLAY, '│')}")
    assert len(plain(row)) == 27


def test_only_the_compact_list_ends_the_last_group_with_a_rule():
    compact = fields(picker.lines(picker.render(grouped(), "", compact=True)))
    assert [field[2] for field in compact][7:9] == ["rule", "3"]
    assert compact[1][3] == f"{OPEN} W widget"
    assert compact[6][3] == "│ main"
    alone = picker.render(Model(grouped().repos[:2]), "", compact=True)
    assert "rule" not in [field[2] for field in fields(picker.lines(alone))]


def test_without_any_group_there_are_no_group_headers():
    assert fields(picker.lines(picker.render(fixture(), "w/main"))) == RENDERED


def test_folding_a_group_hides_its_repos_and_keeps_their_folds(tmp_path, monkeypatch):
    monkeypatch.delenv("FZF_QUERY", raising=False)
    monkeypatch.delenv("FZF_INPUT_STATE", raising=False)
    cache = str(tmp_path)
    (tmp_path / picker.MODEL).write_text(json.dumps(picker.render(grouped(), "w/main")))
    rows = f"reload:{shlex.join([sys.executable, '-m', 'switchboard', '__rows', cache])}"
    assert picker.fold(cache, "2") == f"pos(9)+{rows}"
    assert picker.fold(cache, "0") == f"pos(1)+{rows}"
    assert fields(picker.rows(cache).splitlines()) == [
        ("", "", "0", f"{SHUT}{GROUPED[0][3][1:]}"),
        *GROUPED[10:],
    ]
    assert picker.fold(cache, "3") == f"pos(2)+{rows}"
    assert picker.fold(cache, "rule") == ""
    picker.fold(cache, "0")
    assert fields(picker.rows(cache).splitlines())[8:10] == [
        ("", "", "2", f"  {SHUT} sprocket"),
        ("", "", "3", f"{SHUT} gadget  1 done"),
    ]


@pytest.mark.parametrize(("field", "out"), [("'rule'", "down\n"), ("'1'", "")])
def test_j_steps_over_the_rule(field, out):
    step = KEYS.split(",k,")[0].partition("transform(")[2].removesuffix(")")
    assert sh(step.replace("{3}", field)) == out


def test_a_shut_group_shows_its_most_urgent_dot_in_the_compact_list():
    groups = picker.render(grouped(), "w/main", compact=True)
    assert fields(picker.lines(groups, {0}))[0] == ("", "", "0", f"{SHUT} T tools \x1f ", FILL)
    assert fields(picker.lines(groups))[0] == ("", "", "0", f"{OPEN} T tools \x1f", "")


def test_tab_while_searching_reloads_without_moving_the_cursor(cache, monkeypatch):
    monkeypatch.setenv("FZF_QUERY", "zed")
    monkeypatch.setenv("FZF_INPUT_STATE", "enabled")
    assert picker.fold(cache, "1").startswith("reload:")


def folds_saved() -> list:
    return json.loads((Path.home() / ".local/state/switchboard/state.json").read_text())["folded"]


def test_a_fold_is_saved_by_its_header_s_item_and_every_list_folds_it(cache, tmp_path):
    picker.fold(cache, "1")
    picker.fold(cache, "2")
    assert folds_saved() == [["repo", "", "/w/.bare"], ["other"]]
    other = tmp_path / "other"
    other.mkdir()
    picker.store(str(other), fixture(), "w/main", compact=True)
    assert picker.cached(str(other))[1] == {1, 2}
    picker.fold(str(other), "2")
    assert folds_saved() == [["repo", "", "/w/.bare"]]
    picker.store(cache, fixture(), "w/main")
    assert picker.cached(cache)[1] == {1}


def test_a_fold_in_one_list_shows_at_once_in_its_next_fold_elsewhere(cache, tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    picker.store(str(other), fixture(), "w/main")
    picker.fold(cache, "0")
    picker.fold(str(other), "2")
    assert picker.cached(str(other))[1] == {0, 2}


def test_a_saved_fold_follows_its_repo_to_another_place(cache, tmp_path):
    picker.fold(cache, "0")
    found = fixture()
    moved = dataclasses.replace(found, repos=found.repos[::-1])
    picker.store(cache, moved, "w/main")
    assert picker.cached(cache)[1] == {1}


def test_the_first_saved_fold_keeps_the_folds_the_list_had(cache):
    (Path(cache) / picker.FOLDED).write_text("[0]")
    picker.store(cache, fixture(), "w/main")
    assert picker.cached(cache)[1] == {0}
    picker.fold(cache, "2")
    assert folds_saved() == [["repo", "", "/g/.git"], ["other"]]


def test_a_fold_has_every_other_sidebar_redraw_once_the_folds_settle(cache, monkeypatch):
    from switchboard import sidebar

    settled = []
    monkeypatch.setattr(sidebar, "settle", settled.append)
    monkeypatch.setenv("TMUX_PANE", "%5")
    picker.fold(cache, "1")
    assert settled == ["%5"]


def test_tab_after_a_search_ignores_its_query(cache, monkeypatch):
    """Out of a search, fzf still reports the last search's query, though it no longer filters."""
    monkeypatch.setenv("FZF_QUERY", "zed")
    monkeypatch.setenv("FZF_INPUT_STATE", "hidden")
    assert picker.fold(cache, "1").startswith("pos(4)+reload:")


@pytest.mark.parametrize(("session", "out"), [("'w/main'", "w/main\n"), ("''", "")])
def test_the_preview_runs_through_its_hidden_command(stubs, session, out):
    stubs.tmux.answer("*", code=1, stderr="no server running\n")
    (command,) = [arg for arg in picker.fzf_args("/f", None) if arg.startswith("--preview=")]
    command = command.removeprefix("--preview=")
    expected = [sys.executable, "-m", "switchboard", "__preview", "{1}", "{2}", "/f", "{3}"]
    assert shlex.split(command) == expected
    filled = command.replace("{1}", session).replace("{2}", "'%3'").replace("{3}", "'1'")
    assert plain(sh(filled)) == out


def test_the_preview_names_the_lines_group_first(stubs, tmp_path):
    stubs.tmux.answer("*", code=1, stderr="no server running\n")
    (tmp_path / picker.MODEL).write_text(json.dumps(picker.render(grouped(), "w/main")))
    (command,) = [
        arg for arg in picker.fzf_args(str(tmp_path), None) if arg.startswith("--preview=")
    ]
    command = command.removeprefix("--preview=").replace("{2}", "''")
    assert plain(sh(command.replace("{1}", "w/main").replace("{3}", "'1'"))) == "T tools\nw/main\n"
    assert plain(sh(command.replace("{1}", "gadget").replace("{3}", "'3'"))) == "gadget\n"
    assert plain(sh(command.replace("{1}", "''").replace("{3}", "'rule'"))) == ""


def test_a_repo_headers_preview_shows_its_group_and_sessions(tmp_path):
    (tmp_path / picker.MODEL).write_text(json.dumps(picker.render(grouped(), "w/main")))
    shown = plain(preview.header(str(tmp_path), "1")).splitlines()
    assert shown == ["T tools", "W widget", "", *(d for *_, d in WIDGET_ROWS)]
    assert plain(preview.header(str(tmp_path), "3")).splitlines()[:2] == ["gadget", ""]
    assert plain(preview.header(str(tmp_path), "1", 3)).splitlines() == shown[:3]


def test_a_group_headers_preview_shows_its_repos(tmp_path):
    (tmp_path / picker.MODEL).write_text(json.dumps(picker.render(grouped(), "w/main")))
    assert plain(preview.header(str(tmp_path), "0")).splitlines() == [
        "T tools",
        "",
        "W widget",
        *(d for *_, d in WIDGET_ROWS),
        "",
        "sprocket",
        "│ main",
    ]


def test_tab_binding_runs_through_the_hidden_commands(cache):
    """fzf's side, done by hand: run the Tab binding, then the reload it asks for."""
    tab = bindings(picker.fzf_args(cache, None))["tab"].removeprefix("transform:")
    actions = sh(tab.replace("{3}", "'1'"))
    position, _, reload = actions.strip().partition("+reload:")
    assert position == "pos(4)"
    assert fields(sh(reload).splitlines())[3:5] == [
        ("", "", "1", f"{SHUT} W tools/widget  1 needs you · 1 working"),
        RENDERED[10],
    ]


def test_command_is_the_installed_script(monkeypatch, tmp_path):
    script = tmp_path / "prefix" / "bin" / "switchboard"
    script.parent.mkdir(parents=True)
    script.write_text("#!/bin/sh\n")
    script.chmod(0o755)
    monkeypatch.chdir(tmp_path / "prefix")
    monkeypatch.setattr(sys, "argv", ["bin/switchboard", "sidebar"])
    assert picker.command() == [str(script)]


@pytest.mark.parametrize("name", ["switchboard", "__main__.py", "pytest"])
def test_command_is_the_module_otherwise(monkeypatch, tmp_path, name):
    script = tmp_path / name
    script.write_text("#!/bin/sh\n")
    script.chmod(0o644)
    monkeypatch.setattr(sys, "argv", [str(script)])
    assert picker.command() == [sys.executable, "-m", "switchboard"]


def stand_in(folder: Path, said: str) -> Path:
    script = folder / "switchboard"
    folder.mkdir(parents=True, exist_ok=True)
    script.write_text(f'#!/bin/sh\necho {said} "$@"\n')
    script.chmod(0o755)
    return script


def lasting(monkeypatch, saved: Path, path: str) -> subprocess.CompletedProcess[str]:
    monkeypatch.setattr(picker, "command", lambda: [str(saved)])
    return subprocess.run(
        ["sh", "-c", picker.lasting("__blur", "%5")],
        capture_output=True,
        text=True,
        env={"PATH": path},
    )


def test_a_lasting_command_runs_the_switchboard_it_was_made_by(monkeypatch, tmp_path):
    saved = stand_in(tmp_path / "old", "saved")
    stand_in(tmp_path / "new", "found")
    out = lasting(monkeypatch, saved, f"{tmp_path / 'new'}:/usr/bin:/bin")
    assert (out.returncode, out.stdout, out.stderr) == (0, "saved __blur %5\n", "")


def test_a_lasting_command_runs_the_one_on_path_once_its_own_is_gone(monkeypatch, tmp_path):
    stand_in(tmp_path / "new", "found")
    out = lasting(
        monkeypatch, tmp_path / "old" / "switchboard", f"{tmp_path / 'new'}:/usr/bin:/bin"
    )
    assert (out.returncode, out.stdout, out.stderr) == (0, "found __blur %5\n", "")


def test_a_lasting_command_does_nothing_once_no_switchboard_is_left(monkeypatch, tmp_path):
    out = lasting(monkeypatch, tmp_path / "old" / "switchboard", "/usr/bin:/bin")
    assert (out.returncode, out.stdout, out.stderr) == (0, "", "")


SERVER = "/tmp/stub 1"


@pytest.fixture
def moving(tmp_path, monkeypatch, stubs):
    """A picker's folder holding the fixture, out of a search, inside tmux with no sidebars."""
    monkeypatch.delenv("FZF_QUERY", raising=False)
    monkeypatch.delenv("FZF_INPUT_STATE", raising=False)
    monkeypatch.setenv("TMUX", "/tmp/stub,1,0")
    folder = tmp_path / "moving"
    folder.mkdir()
    picker.store(str(folder), fixture(), "w/main")
    return str(folder)


def move(folder: str, monkeypatch, at: int, step: int) -> str:
    monkeypatch.setenv("FZF_POS", str(at))
    return picker.move(folder, step)


def saved() -> dict:
    return json.loads((Path.home() / ".local/state/switchboard/state.json").read_text())


def test_render_names_each_header_and_line_as_an_item():
    groups = picker.render(fixture(), "w/main")
    assert [group["item"] for group in groups] == [
        ["repo", "", "/g/.git"],
        ["repo", "", "/w/.bare"],
        ["other"],
    ]
    assert groups[1]["items"] == [
        ["row", "/w/.bare", "/src/w/main"],
        ["agent", "/src/w/main", "%1"],
        ["agent", "/src/w/main", "%2"],
        ["row", "/w/.bare", "/src/w/feat/x"],
        ["agent", "/src/w/feat/x", "%1"],
        ["row", "/w/.bare", "/src/w/zed"],
    ]
    assert groups[2]["items"][0] == ["row", "other", "scratch"]
    tools = picker.render(grouped(), "w/main")
    assert tools[0]["item"] == ["group", "tools"]
    assert tools[1]["item"] == ["repo", "tools", "/w/.bare"]


def test_j_moves_a_repo_down_and_keeps_the_cursor_on_it(moving, monkeypatch):
    rows = f"reload:{shlex.join([sys.executable, '-m', 'switchboard', '__rows', moving])}"
    assert move(moving, monkeypatch, 1, 1) == f"pos(8)+{rows}"
    assert saved() == {"version": 1, "repos": {"": ["/w/.bare", "/g/.git"]}}
    assert fields(picker.rows(moving).splitlines()) == [
        *[(s, p, "0", d) for s, p, _, d in RENDERED[3:10]],
        *[(s, p, "1", d) for s, p, _, d in RENDERED[:3]],
        *RENDERED[10:],
    ]


def test_k_moves_a_worktree_row_up_with_its_agents(moving, monkeypatch):
    assert move(moving, monkeypatch, 8, -1).startswith("pos(5)+reload:")
    assert saved()["rows"] == {"/w/.bare": ["/src/w/feat/x", "/src/w/main", "/src/w/zed"]}
    assert fields(picker.rows(moving).splitlines())[4:10] == [
        *RENDERED[7:9],
        *RENDERED[4:7],
        RENDERED[9],
    ]


def test_j_moves_an_agent_within_its_row(moving, monkeypatch):
    assert move(moving, monkeypatch, 6, 1).startswith("pos(7)+reload:")
    assert saved()["agents"] == {SERVER: {"/src/w/main": ["%2", "%1"]}}
    assert [line[1] for line in fields(picker.rows(moving).splitlines())[4:7]] == [
        "%1",
        "%2",
        "%1",
    ]


@pytest.mark.parametrize(("at", "step"), [(1, -1), (11, 1), (13, -1), (0, 1), (99, 1)])
def test_a_move_at_an_end_or_off_the_list_does_nothing(moving, monkeypatch, at, step):
    assert move(moving, monkeypatch, at, step) == ""
    assert not (Path.home() / ".local/state/switchboard/state.json").exists()


def test_a_move_while_searching_does_nothing(moving, monkeypatch):
    monkeypatch.setenv("FZF_INPUT_STATE", "enabled")
    assert move(moving, monkeypatch, 1, 1) == ""


def test_a_folded_repo_moves_and_stays_folded(moving, monkeypatch):
    picker.fold(moving, "0")
    assert move(moving, monkeypatch, 1, 1).startswith("pos(8)+reload:")
    assert fields(picker.rows(moving).splitlines())[7] == ("", "", "1", f"{SHUT} gadget  1 done")


def test_a_move_has_every_other_sidebar_redraw_once_the_moves_settle(moving, monkeypatch):
    from switchboard import sidebar

    settled = []
    monkeypatch.setattr(sidebar, "settle", settled.append)
    monkeypatch.setenv("TMUX_PANE", "%5")
    move(moving, monkeypatch, 1, 1)
    assert settled == ["%5"]


def test_the_picker_and_its_search_hold_j_and_k_capitals(picking):
    """Alt-j and Alt-k move an item too, as vim users often map them to."""
    picking.fzf.reply(code=130)
    cli.main([])
    keys = bindings(picked(picking)["args"])
    assert keys["/"].startswith(f"show-input+clear-query+unbind({HELD})")
    for key, step in (("J", "1"), ("K", "-1"), ("alt-j", "1"), ("alt-k", "-1")):
        command = shlex.split(keys[key].removeprefix("transform:"))
        assert command[3:] == ["__move", picking_folder(picked(picking)["args"]), step]


def test_g_and_shift_g_jump_to_either_end_of_the_picker():
    """`gg`, as in vim, is `g` twice."""
    assert {"g:first", "G:last"} <= set(picker.keys("/f").split(","))


def picking_folder(args: list[str]) -> str:
    tab = bindings(args)["tab"].removeprefix("transform:")
    return shlex.split(tab)[4]


def test_a_move_in_the_agent_view_does_nothing(moving, monkeypatch):
    from switchboard import roster

    roster.keep(moving, roster.AGENTS, "w/main")
    assert move(moving, monkeypatch, 1, 1) == ""
    assert not (Path.home() / ".local/state/switchboard/state.json").exists()


def test_a_move_keeps_the_current_session_s_band_as_wide(moving, monkeypatch):
    picker.store(moving, fixture(), "w/main", across=60)

    def band() -> str:
        lines = picker.rows(moving).splitlines()
        return next(line.split("\t")[3] for line in lines if line.startswith("w/main"))

    before = band()
    move(moving, monkeypatch, 1, 1)
    assert band() == before


def counting(folder: str, typed: str) -> None:
    """The digits bindings, run as fzf runs them for each of `typed`."""
    keys = bindings(picker.list_args(folder, None, picker.keys(folder), ("", ""), "abort"))
    for digit in typed:
        action = keys["0" if digit == "0" else "1,2,3,4,5,6,7,8,9"]
        command = action.removeprefix("execute-silent(").removesuffix(")")
        subprocess.run(["sh", "-c", command], env={**os.environ, "FZF_KEY": digit}, check=False)


def test_digits_build_a_count_that_cant_start_with_0(tmp_path):
    counting(str(tmp_path), "0120")
    assert (tmp_path / picker.COUNT).read_text() == "120"


DOWN = "down+transform([ {3} = rule ] && echo down)"


@pytest.mark.parametrize(
    ("typed", "field", "total", "out"),
    [
        ("", "1", "", ""),
        ("1", "1", "", ""),
        ("1", "rule", "", "down"),
        ("3", "1", "", f"{DOWN}+{DOWN}"),
        ("3", "rule", "", f"down+{DOWN}+{DOWN}"),
        ("40", "1", "3", f"{DOWN}+{DOWN}"),
    ],
)
def test_a_count_finishes_j_that_many_steps_on(tmp_path, monkeypatch, typed, field, total, out):
    """fzf has taken the first step; the rest each step over the rule as one does."""
    monkeypatch.setenv("FZF_TOTAL_COUNT", total)
    if typed:
        (tmp_path / picker.COUNT).write_text(typed)
    assert picker.counted(str(tmp_path), "down", field, ("rule",)) == out
    assert not (tmp_path / picker.COUNT).exists()


@pytest.mark.parametrize(
    ("typed", "field", "out"), [("", "'rule'", "down\n"), ("2", "'1'", f"{DOWN}\n")]
)
def test_j_after_a_count_asks_switchboard_for_the_rest(tmp_path, typed, field, out):
    folder = str(tmp_path)
    if typed:
        (tmp_path / picker.COUNT).write_text(typed)
    step = picker.keys(folder).split(",k,")[0].partition("transform(")[2].removesuffix(")")
    assert sh(step.replace("{3}", field)) == out
    assert not (tmp_path / picker.COUNT).exists()


def test_other_keys_drop_a_count(cache):
    count = Path(cache, picker.COUNT)
    for act in (lambda: picker.fold(cache, "1"), lambda: picker.fold(cache, "rule")):
        count.write_text("3")
        act()
        assert not count.exists()
    count.write_text("3")
    keys = bindings(picker.list_args(cache, None, picker.keys(cache), ("", ""), "abort"))
    sh(keys["esc"].removeprefix("transform:"))
    assert not count.exists()


@pytest.fixture
def busy(cache):
    agents = roster.saved(roster.entries(fixture(), "w/main"))
    Path(cache, picker.AGENTS).write_text(json.dumps(agents))
    return cache


@pytest.mark.parametrize(
    ("at", "step", "typed", "out"),
    [
        ("1", 1, "", "pos(2)"),
        ("3", 1, "", "pos(5)"),
        ("6", 1, "", "pos(8)"),
        ("9", 1, "", ""),
        ("8", -1, "", "pos(6)"),
        ("4", -1, "", "pos(3)"),
        ("1", 1, "3", "pos(5)"),
        ("1", 1, "99", "pos(9)"),
    ],
)
def test_ctrl_d_and_ctrl_u_jump_to_the_next_agent_that_isnt_idle(
    busy, monkeypatch, at, step, typed, out
):
    """A worktree's row counts as its most urgent agent: `w/main`'s idle teammate and `scratch`
    are passed over."""
    monkeypatch.setenv("FZF_POS", at)
    if typed:
        Path(busy, picker.COUNT).write_text(typed)
    assert picker.jump(busy, step) == out
    assert not Path(busy, picker.COUNT).exists()


def test_ctrl_d_and_ctrl_u_jump_in_the_agent_view_too(busy, monkeypatch):
    roster.keep(busy, roster.AGENTS, "w/main")
    monkeypatch.setenv("FZF_POS", "1")
    assert picker.jump(busy, 1) == "pos(2)"


@pytest.mark.parametrize(("step", "out"), [(1, "delete-char"), (-1, "unix-line-discard")])
def test_ctrl_d_and_ctrl_u_edit_a_search(busy, monkeypatch, step, out):
    monkeypatch.setenv("FZF_INPUT_STATE", "enabled")
    assert picker.jump(busy, step) == out


def test_ctrl_d_and_ctrl_u_run_through_the_hidden_command(busy, monkeypatch):
    keys = bindings(picker.fzf_args(busy, None))
    command = shlex.split(keys["ctrl-d"].removeprefix("transform:"))
    assert command == [sys.executable, "-m", "switchboard", "__jump", busy, "1"]
    monkeypatch.setenv("FZF_POS", "1")
    assert sh(keys["ctrl-d"].removeprefix("transform:")) == "pos(2)\n"
