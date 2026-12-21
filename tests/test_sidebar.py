"""The sidebar, against the stub tmux and fzf, and a local listener standing in for fzf's."""

from __future__ import annotations

import dataclasses
import itertools
import json
import os
import re
import shlex
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import pytest

from switchboard import attention, cards, cli, model, picker, roster, sidebar, snapshot
from switchboard.git import Status, Worktree
from switchboard.model import Model, Repo, Row
from switchboard.projects import Group, Label
from switchboard.tmux import Pane, Session

PANE = "%5"
SCRIPT = os.path.join(os.path.dirname(sys.executable), "switchboard")
SELF = [sys.executable, "-m", "switchboard"]
HELD = "j,k,J,K,g,G,/,q,[,],0,1,2,3,4,5,6,7,8,9"
DOT, FILL, OPEN, SHUT, HERE = "\ueabc", "\uf111", "\uf0d7", "\uf0da", "\uf192"
TEXT, OVERLAY = "38;2;202;211;245", "38;2;128;135;162"
RED, GREEN, PEACH = "38;2;237;135;150", "38;2;166;218;149", "38;2;245;169;127"
BACK = f"search()+hide-input+rebind({HELD})"
VIEWING = [
    *("display-message", "-p", "-t", PANE, "#{window_id}\t#{@switchboard-view}", ";"),
    *("list-clients", "-F", "#{client_name}\t#{window_id}"),
]


@pytest.fixture(autouse=True)
def dark(monkeypatch):
    monkeypatch.setenv("SWITCHBOARD_THEME", "dark")


def esc(code: str, text: str) -> str:
    return f"\x1b[{code}m{text}\x1b[0m"


def plain(text: str) -> str:
    return re.sub(r"\x1b\[[0-9;]*m", "", text)


def fields(lines) -> list[tuple[str, ...]]:
    return [tuple(plain(line).split("\t")) for line in lines]


def items(text: str) -> list[str]:
    """fzf's `--read0` input, where every item ends with a NUL."""
    assert text == "" or text.endswith("\0")
    return text.split("\0")[:-1]


def worktree(name: str, branch: str, repo: str, *agents: tuple, status=None) -> Row:
    panes = tuple(Pane(name, window, f"%{window}", "claude", *state) for window, *state in agents)
    tree = Worktree(f"/src/{name}", branch, repo)
    return Row(Session(name, "", f"/src/{name}"), tree, panes, status)


def widget() -> Repo:
    return Repo(
        "/w/.bare",
        "widget",
        "main",
        (
            worktree(
                "w/main",
                "main",
                "/w",
                (1, "lead", "working", ("lead",)),
                (2, "teammate", "idle"),
                status=Status(2, 13),
            ),
            worktree("w/feat/x", "feat/x", "/w", (1, "lead", "working"), status=Status(0, 1)),
            worktree("w/zed", "zed", "/w"),
        ),
        Label("W", "tools/widget"),
    )


def gadget() -> Repo:
    return Repo(
        "/g/.git", "gadget", "main", (worktree("gadget", "main", "/g", (3, "lead", "done")),)
    )


def fixture(git_status: bool = True) -> Model:
    other = (
        Row(Session("scratch", "", "/tmp"), None, (Pane("scratch", 4, "%9", "claude", "lead"),)),
        Row(Session("home", "", "/home"), None),
    )
    return Model((gadget(), widget()), other)


WIDTH = 29  # 32 columns, less fzf's pointer, marker and scrollbar


def edged(text: str, dot: str, width: int = WIDTH) -> str:
    """`text`, then `dot` in the last but one of `width` columns, or straight after `text` when
    there's no room."""
    return text.ljust(width - 2) + dot


LISTED = [
    ("", "", "0", f"{OPEN} gadget"),
    ("gadget", "%3", "0", "│ main    ", FILL),
    ("", "", "1", f"{OPEN} W tools/widget"),
    ("w/main", "%1", "1", "│ main    ", FILL),
    ("w/feat/x", "%1", "1", "│ feat/x  ", FILL),
    ("w/zed", "", "1", "│ zed"),
    ("", "", "2", f"{OPEN} other"),
    ("scratch", "%9", "2", "│ scratch ", DOT),
    ("home", "", "2", "│ home"),
]


def compact(width: int = WIDTH) -> list[tuple[str, ...]]:
    """The compact list as the sidebar shows it in `width` columns."""
    return [(*item[:3], edged(*item[3:], width)) if item[4:] else item for item in LISTED]


COMPACT = compact()
SHUT_W = ("", "", "1", edged(f"{SHUT} W tools/widget ", FILL))
GADGET = ("gadget", "%3", "", "✓ gadget · claude\n  done")
W_MAIN = ("w/main", "%1", "", "▲ w/main · claude\n  needs you")


def gap(blank: int) -> tuple[str, ...]:
    return ("", "", cards.GAP, "\n" * blank + "─" * WIDTH)


@pytest.fixture
def sized(monkeypatch):
    """fzf's size, as it gives it to a reload."""
    monkeypatch.setenv("FZF_LINES", "20")
    monkeypatch.setenv("FZF_COLUMNS", "32")


def bindings(args: list[str]) -> dict[str, str]:
    found = {}
    for flag, value in itertools.pairwise(args):
        if flag == "--bind":
            key, _, action = value.partition(":")
            found[key] = action
    return found


def sh(command: str, **env: str) -> str:
    result = subprocess.run(
        ["sh", "-c", command],
        capture_output=True,
        text=True,
        timeout=30,
        env={**os.environ, **env},
    )
    assert result.stderr == ""
    return result.stdout


def test_the_compact_list_has_worktrees_and_their_dots_only():
    """Each dot is a field of its own, for the sidebar to place."""
    groups = picker.render(fixture(), "w/main", compact=True)
    assert fields(picker.lines(groups)) == LISTED
    assert [group["title"] for group in groups] == ["gadget", "tools/widget", "other"]
    lines = [line.split("\t")[3:] for line in picker.lines(groups)]
    assert lines[0] == [f"{esc(TEXT, OPEN)} {esc(f'1;{TEXT}', 'gadget')}"]
    band = "\x1b[48;2;54;58;79m"
    assert lines[3][0] == f"{band}{esc(OVERLAY, '│')}{band} {esc(f'1;{TEXT}', 'main')}{band}    "
    assert lines[3][1] == f"{esc(RED, FILL)}{band}\x1b[0m"
    assert lines[4][1] == esc(PEACH, FILL)
    assert lines[7][1] == esc(GREEN, DOT)


def test_the_compact_list_cuts_long_names_short_to_keep_the_dots():
    long = "feat/" + "x" * 50
    found = Model(
        (Repo("/w", "w", "main", (worktree("w/long", long, "/w", (1, "lead", "done")),)),)
    )
    shown = fields(picker.lines(picker.render(found, "", compact=True)))[1][3:]
    assert shown == (f"│ {long[: picker.NARROW - 1]}… ", FILL)
    assert fields(picker.lines(picker.render(found, "")))[1][3].startswith(f"│ {long}  ")


def test_the_picker_keeps_its_full_list():
    groups = picker.render(fixture(), "w/main")
    assert len(list(picker.lines(groups))) == len(COMPACT) + 5
    assert "~2 ↑13" in plain(groups[1]["rows"][0])


def test_a_folded_repo_shows_its_most_urgent_dot():
    plainer = Repo("/p", "plain", "main", (worktree("p", "main", "/p"),))
    found = Model((gadget(), widget(), plainer), fixture().other)
    groups = picker.render(found, "w/main", compact=True)
    shut = [line.split("\t")[3:] for line in picker.lines(groups, folded=range(4))]
    assert [[plain(part) for part in line] for line in shut] == [
        [f"{SHUT} gadget ", FILL],
        [f"{SHUT} W tools/widget ", FILL],
        [f"{SHUT} plain"],
        [f"{SHUT} other ", DOT],
    ]
    assert shut[0][1] == esc(GREEN, FILL)
    assert shut[1][1] == esc(RED, FILL)
    assert shut[3][1] == esc(GREEN, DOT)


def test_a_long_title_is_cut_short_to_keep_a_folded_repo_s_dot():
    long = "x" * 40
    found = Model(
        (Repo("/w", long, "main", (worktree("w/a", "main", "/w", (1, "lead", "done")),)),)
    )
    groups = picker.render(found, "", compact=True)
    shut = fields(picker.lines(groups, folded=[0]))[0][3:]
    assert shut == (f"{SHUT} {long[:23]}… ", FILL)
    assert fields(picker.lines(groups))[0][3] == f"{OPEN} {long[:23]}…"
    assert groups[0]["title"] == long
    assert fields(picker.lines(picker.render(found, "")))[0][3].startswith(f"{OPEN} {long}  ")


@pytest.fixture
def inside(stubs, monkeypatch, tmp_path):
    """Inside tmux in pane %5 of `w/main`, 30 rows of 32 columns, with fzf 0.59 and the fixture
    model."""
    monkeypatch.setenv("TMUX", "/tmp/stub,1,0")
    monkeypatch.setenv("TMUX_PANE", PANE)
    monkeypatch.setenv("LINES", "30")
    monkeypatch.setenv("COLUMNS", "32")
    monkeypatch.setattr(model, "load", fixture)
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    monkeypatch.setattr(sidebar, "become", becoming(monkeypatch))
    stubs.tmux.answer("display-message", stdout="w/main\n")
    stubs.fzf.reply("0.59.0\n")
    return stubs


# What a test's fzf exits with to stand for becoming `__restart`, which the real fzf does in place.
BECOME = 75


def becoming(monkeypatch):
    """`sidebar.become` without replacing the test's own process: it runs fzf and gives its exit
    code, and runs `__restart` here when fzf ends as though it had become that."""

    def became(argv: list[str], env: dict[str, str], source: str) -> int:
        with open(source, encoding="utf-8") as stdin:
            ran = subprocess.run(argv, stdin=stdin, env=env, stdout=subprocess.DEVNULL, check=False)
        if ran.returncode != BECOME:
            return ran.returncode
        for name in (sidebar.FOLDER, "FZF_API_KEY"):
            monkeypatch.setenv(name, env[name])
        return cli.main(["__restart"])

    return became


def opened(stubs) -> dict:
    version, call = stubs.fzf.calls()
    assert version["args"] == ["--version"]
    return call


def test_the_readmes_resurrect_rules_match_the_sidebar_as_ps_shows_it():
    """tmux-resurrect saves the full command of the pane's shell's child, which is the sidebar's
    Python while it draws, then the fzf it becomes, through any wrapper on PATH."""
    readme = (Path(__file__).parents[1] / "README.md").read_text(encoding="utf-8")
    (line,) = re.findall(r"^set -g @resurrect-processes '(.*)'$", readme, re.MULTILINE)
    rules = [rule.partition("->") for rule in shlex.split(line)]
    assert {target for _, _, target in rules} == {"switchboard sidebar"}
    matches = [match.removeprefix("~") for match, _, _ in rules]
    python = " ".join([*SELF, "sidebar"])
    fzf = " ".join(["/opt/homebrew/bin/fzf", *sidebar.fzf_args("/f")])
    for shown in (python, fzf):
        assert any(match in shown for match in matches), shown


def test_keys_and_look(inside):
    stubs = inside
    stubs.fzf.reply(code=130)
    assert cli.main(["sidebar"]) == 130
    call = opened(stubs)
    args = call["args"]
    for arg in ("--no-input", "--no-sort", "--delimiter=\t", "--with-nth=4", "--no-info"):
        assert arg in args
    assert "--read0" in args
    assert "--listen=127.0.0.1:0" in args
    assert not [arg for arg in args if arg.startswith("--preview")]
    assert [arg for arg in args if arg.startswith("--color")] == ["--color=bg+:#363a4f"]
    keys = bindings(args)
    assert keys["/"] == f"show-input+clear-query+unbind({HELD})"
    assert shlex.split(keys["start"].removeprefix("execute-silent:")) == [*SELF, "__listen"]
    enter = shlex.split(keys["enter,double-click"].removeprefix("transform:"))
    assert enter == [*SELF, "__switch", "{1}", "{2}"]
    tab = shlex.split(keys["tab"].removeprefix("transform:"))
    assert tab[:4] == [*SELF, "__fold0"]
    assert tab[5] == "{3}"
    assert shlex.split(keys["resize"].removeprefix("reload:")) == [*SELF, "__rows0", tab[4]]
    assert args[args.index(sidebar.keys(tab[4])) - 1] == "--bind"
    assert fields(items(call["stdin"])) == [*COMPACT, gap(30 - 9 - 3), GADGET]


def test_the_sidebar_leaves_the_folder_it_started_in(inside, tmp_path, monkeypatch):
    """A worktree can be removed while the sidebar runs, and every `sh` started in it then
    complains that its folder is gone."""
    worktree = tmp_path / "worktree"
    worktree.mkdir()
    monkeypatch.chdir(worktree)
    inside.fzf.reply(code=130)
    cli.main(["sidebar"])
    assert Path.cwd().resolve() == Path.home().resolve()


def test_the_current_line_is_highlighted_across_and_each_dot_keeps_off_its_edge(inside):
    """fzf fills the current item's lines to its `WIDTH` columns, and a dot sits in the last but
    one of them."""
    stubs = inside
    stubs.fzf.reply(code=130)
    cli.main(["sidebar"])
    call = opened(stubs)
    assert "--highlight-line" in call["args"]
    shown = [item[3] for item in fields(items(call["stdin"]))]
    assert shown[3] == f"│ main{' ' * 21}{FILL}"
    dotted = [text for text in shown if text.rstrip().endswith((FILL, DOT))]
    assert [len(text) for text in dotted] == [WIDTH - 1] * 4


def test_the_longest_name_and_title_keep_their_cuts_and_a_space_before_the_dot(tmp_path, sized):
    long = "x" * 40
    row = worktree("w/long", "feat/" + long, "/w", (1, "lead", "done"))
    groups = picker.render(Model((Repo("/w", long, "main", (row,)),)), "", compact=True)
    (tmp_path / picker.MODEL).write_text(json.dumps(groups))
    assert fields(items(sidebar.rows(str(tmp_path))))[1][3] == f"│ feat/{long[:18]}… {FILL}"
    (tmp_path / picker.FOLDED).write_text("[0]")
    assert fields(items(sidebar.rows(str(tmp_path))))[0][3] == f"{SHUT} {long[:23]}… {FILL}"


@pytest.mark.parametrize(("keys", "move"), [("j,down", "down"), ("k,up", "up")])
def test_j_and_k_step_over_the_gap(keys, move):
    """fzf's side: the move, then a transform on the item it lands on."""
    found = {key: (action, step) for key, action, step in STEPS.findall(KEYS)}
    action, step = found[keys]
    assert action == move
    assert sh(step.replace("{3}", shlex.quote(cards.GAP))) == f"{move}\n"
    for group in ("1", ""):
        assert sh(step.replace("{3}", shlex.quote(group))) == ""
    assert KEYS.endswith(",q:ignore")


KEYS = sidebar.keys("/f")
STEPS = re.compile(r"(?:^|,)([a-z][a-z,]*):([a-z]+)\+transform\(([^)]*)\)")


def test_g_and_shift_g_jump_to_either_end_and_a_search_types_them():
    """fzf's `first` is the list's first row; `last` is the newest card, or the list's last row
    when there are no cards."""
    assert {"g:first", "G:last"} <= set(KEYS.split(","))
    keys = bindings(sidebar.fzf_args("/f"))
    assert keys["/"] == f"show-input+clear-query+unbind({HELD})"
    assert sh(keys["esc"].removeprefix("transform:"), FZF_INPUT_STATE="enabled") == BACK


def test_the_pickers_search_holds_the_sidebars_keys():
    keys = bindings(picker.fzf_args("/f", None))
    assert keys["/"].startswith(f"show-input+clear-query+unbind({HELD})+")
    assert picker.back("") == f"search()+hide-input+rebind({HELD})"


def test_with_no_cards_the_sidebar_is_the_list_alone(inside, monkeypatch):
    """No agent outside the sidebar's own session needs the user or is done."""
    stubs = inside
    stubs.fzf.reply(code=130)
    calm = Model((widget(),), fixture().other)
    monkeypatch.setattr(model, "load", lambda git_status=True: calm)
    cli.main(["sidebar"])
    shown = fields(items(opened(stubs)["stdin"]))
    assert [item[3] for item in shown] == [item[3] for item in COMPACT[2:]]


def test_enter_on_a_card_lands_on_its_agents_pane(stubs, monkeypatch, sized, tmp_path):
    monkeypatch.setattr(model, "load", fixture)
    monkeypatch.setenv("TMUX_PANE", PANE)
    stubs.tmux.answer("display-message", stdout="w/main\n")
    *_, card = fields(items(sidebar.redraw(str(tmp_path))))
    assert card == GADGET
    assert enter(*card[:2]) == BACK
    assert stubs.tmux.calls()[-1] == ["switch-client", "-t", "%3"]


@pytest.mark.parametrize("group", ["", cards.GAP])
def test_tab_on_a_card_or_the_gap_folds_nothing(tmp_path, group):
    (tmp_path / picker.MODEL).write_text(json.dumps(picker.render(fixture(), "", compact=True)))
    tab = bindings(sidebar.fzf_args(str(tmp_path)))["tab"].removeprefix("transform:")
    assert sh(tab.replace("{3}", shlex.quote(group))).strip() == ""
    assert not (tmp_path / picker.FOLDED).exists()


def test_a_fold_or_a_resize_fits_the_stack_again(stubs, monkeypatch, sized, tmp_path):
    """fzf's side: Tab's reload and the resize's, each sized by fzf's rows and columns."""
    monkeypatch.setattr(model, "load", fixture)
    monkeypatch.setenv("TMUX_PANE", PANE)
    stubs.tmux.answer("display-message", stdout="w/main\n")
    sidebar.redraw(str(tmp_path))
    keys = bindings(sidebar.fzf_args(str(tmp_path)))
    resize = keys["resize"].removeprefix("reload:")
    assert fields(items(sh(resize))) == [*COMPACT, gap(20 - 9 - 3), GADGET]
    tab = keys["tab"].removeprefix("transform:")
    reload = sh(tab.replace("{3}", "'1'"), FZF_INPUT_STATE="hidden").partition("+reload:")[2]
    assert fields(items(sh(reload))) == [
        *COMPACT[:2],
        SHUT_W,
        *COMPACT[6:],
        gap(20 - 6 - 3),
        GADGET,
    ]
    narrow = compact(19)
    assert fields(items(sh(resize, FZF_LINES="8", FZF_COLUMNS="22"))) == [
        *narrow[:2],
        ("", "", "1", edged(f"{SHUT} W tools/widget ", FILL, 19)),
        *narrow[6:],
        ("", "", cards.GAP, "─" * 19),
        ("gadget", "%3", "", "✓ gadget · claude\n  done"),
    ]
    assert fields(items(sh(resize, FZF_COLUMNS="44")))[1][3] == edged("│ main", FILL, 41)
    assert fields(items(sh(resize, FZF_COLUMNS="14")))[1][3] == f"│ main    {FILL}"


def test_tab_folds_through_the_hidden_commands_and_reloads_nul_separated_items(tmp_path, sized):
    """fzf's side, done by hand: run the Tab binding, then the reload it asks for."""
    (tmp_path / picker.MODEL).write_text(json.dumps(picker.render(fixture(), "", compact=True)))
    tab = bindings(sidebar.fzf_args(str(tmp_path)))["tab"].removeprefix("transform:")
    actions = sh(tab.replace("{3}", "'1'"), FZF_INPUT_STATE="hidden")
    position, _, reload = actions.strip().partition("+reload:")
    assert position == "pos(3)"
    assert shlex.split(reload) == [*SELF, "__rows0", str(tmp_path)]
    assert fields(items(sh(reload))) == [*COMPACT[:2], SHUT_W, *COMPACT[6:]]


def test_no_key_but_ctrl_c_closes_it(inside):
    stubs = inside
    stubs.fzf.reply(code=130)
    cli.main(["sidebar"])
    args = opened(stubs)["args"]
    closing = [arg for arg in args if "accept" in arg or "abort" in arg]
    assert [arg.partition(":")[0] for arg in closing] == ["ctrl-c"]


def test_no_hints_show_in_or_out_of_a_search(inside):
    stubs = inside
    stubs.fzf.reply(code=130)
    cli.main(["sidebar"])
    args = opened(stubs)["args"]
    assert not [arg for arg in args if arg.startswith("--header") or "change-header" in arg]


@pytest.mark.parametrize(
    ("state", "out"),
    [("enabled", BACK), ("hidden", "ignore\n")],
)
def test_esc_leaves_a_search_else_does_nothing(state, out):
    key = bindings(sidebar.fzf_args("/f"))["esc"].removeprefix("transform:")
    assert sh(key, FZF_INPUT_STATE=state) == out


def enter(session: str, pane: str) -> str:
    """Enter's binding, as fzf runs it on a line with `session` and `pane`."""
    binding = bindings(sidebar.fzf_args("/f"))["enter,double-click"]
    command = binding.removeprefix("transform:").replace("{1}", shlex.quote(session))
    return sh(command.replace("{2}", shlex.quote(pane)), TMUX_PANE=PANE)


def test_enter_lands_the_client_on_the_agents_pane_and_leaves_any_search(stubs):
    assert enter("w/feat/x", "%1") == BACK
    assert stubs.tmux.calls() == [["switch-client", "-t", "%1"]]


def test_enter_on_a_session_without_agents_switches_to_it(stubs):
    assert enter("w/zed", "") == BACK
    assert stubs.tmux.calls() == [["switch-client", "-t", "=w/zed"]]


def test_enter_on_a_pane_gone_since_falls_back_to_its_session(stubs):
    stubs.tmux.answer("switch-client -t %1", code=1, stderr="can't find pane: %1\n")
    assert enter("w/feat/x", "%1") == BACK
    assert stubs.tmux.calls() == [
        ["switch-client", "-t", "%1"],
        ["switch-client", "-t", "=w/feat/x"],
    ]


def test_enter_on_a_header_does_nothing(stubs):
    assert enter("", "") == ""
    assert stubs.tmux.calls() == []


def test_start_records_the_port_and_key_on_its_pane_then_shares_the_model_again(stubs):
    """A change while it started could have shared a model it missed."""
    start = bindings(sidebar.fzf_args("/f"))["start"].removeprefix("execute-silent:")
    assert sh(start, TMUX_PANE=PANE, FZF_PORT="53122", FZF_API_KEY="k3y") == ""
    (call,) = stubs.tmux.calls()
    assert call[:-1] == [
        *("set-option", "-p", "-t", PANE, "@switchboard-sidebar", "53122 k3y", ";"),
        *("run-shell", "-b"),
    ]
    assert shlex.split(call[-1]) == [*SELF, "__share"]


# An `fzf` that keeps what the sidebar gave it: some of its environment, the files in the
# sidebar's folder, and its input.
SPY = """#!{python}
import json, os, sys

if sys.argv[1:] == ["--version"]:
    print("0.59.0")
    sys.exit(0)
folder = os.environ.get("SWITCHBOARD_SIDEBAR", "")
names = (
    "FZF_API_KEY",
    "SWITCHBOARD_SIDEBAR",
    "SWITCHBOARD_THEME",
    "SWITCHBOARD_PICKED_THEME",
    "SWITCHBOARD_SIDEBAR_THEME",
)
found = {{
    "env": {{name: os.environ[name] for name in names if name in os.environ}},
    "cache": os.path.isdir(folder) and sorted(os.listdir(folder)),
    "stdin": sys.stdin.read(),
}}
with open({seen!r}, "w") as out:
    json.dump(found, out)
sys.exit(130)
"""


def test_fzf_gets_an_api_key_the_folder_and_the_theme_it_starts_in(inside, monkeypatch, tmp_path):
    """Each reload finds the theme again, so a long-lived sidebar follows it, and one that finds
    another than fzf started in starts fzf again."""
    monkeypatch.delenv("SWITCHBOARD_THEME")
    trigger = Path(os.environ["XDG_DATA_HOME"], "theme-monitor", "theme-change.trigger")
    trigger.parent.mkdir(parents=True)
    trigger.write_text("light\n")
    seen = tmp_path / "seen.json"
    (tmp_path / "bin" / "fzf").write_text(SPY.format(python=sys.executable, seen=str(seen)))
    assert cli.main(["sidebar"]) == 130
    found = json.loads(seen.read_text())
    assert set(found["env"]) == {"FZF_API_KEY", "SWITCHBOARD_SIDEBAR", "SWITCHBOARD_SIDEBAR_THEME"}
    assert found["env"]["SWITCHBOARD_SIDEBAR_THEME"] == "light"
    assert re.fullmatch("[0-9a-f]{32}", found["env"]["FZF_API_KEY"])
    assert found["cache"] == sorted(
        [
            *(sidebar.CARDS, picker.FOLDED, picker.MODEL, picker.SOURCE, sidebar.SHOWN),
            *(sidebar.NEXT, sidebar.INPUT),
            *(sidebar.MOVES, roster.VIEW, sidebar.VIEWERS),
        ]
    )
    assert esc("38;2;210;15;57", FILL) in found["stdin"]


def test_ctrl_c_ends_it_after_unsetting_its_pane_option_and_removing_its_folder(
    stubs, monkeypatch, tmp_path
):
    folder = tmp_path / "switchboard-x"
    folder.mkdir()
    binding = bindings(sidebar.fzf_args(str(folder)))["ctrl-c"]
    command = binding.removeprefix("execute-silent(").removesuffix(")+abort")
    assert shlex.split(command) == [*SELF, "__done", str(folder)]
    monkeypatch.setenv("TMUX_PANE", PANE)
    assert cli.main(shlex.split(command)[len(SELF) :]) == 0
    assert stubs.tmux.calls() == [
        [
            *("set-option", "-p", "-u", "-t", PANE, "@switchboard-sidebar", ";"),
            *("set-hook", "-p", "-u", "-t", PANE, "pane-focus-out"),
        ]
    ]
    assert not folder.exists()


def test_the_sidebar_becomes_fzf_reading_its_first_list(inside, monkeypatch):
    """No Python stays behind fzf."""
    seen = {}

    def became(argv, env, source):
        seen.update(argv=argv, key=env["FZF_API_KEY"], stdin=Path(source).read_text())
        return 0

    monkeypatch.setattr(sidebar, "become", became)
    assert cli.main(["sidebar"]) == 0
    assert seen["argv"][0] == "fzf"
    assert len(seen["key"]) == 32
    assert fields(items(seen["stdin"]))[0][3] == COMPACT[0][3]


def test_become_replaces_the_process_reading_the_list(tmp_path):
    source = tmp_path / "input"
    source.write_text("a\0b\0")
    script = (
        "import sys; from switchboard import sidebar; "
        f"sidebar.become(['sh', '-c', 'cat; exit 7'], {{}}, {str(source)!r}); print('stayed')"
    )
    result = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True)
    assert (result.returncode, result.stdout) == (7, "a\0b\0")


def test_a_new_sidebar_draws_from_the_model_last_shared(inside, monkeypatch):
    rows = (Row(Session("w/main", "", "/w"), None), Row(Session("shared", "", "/s"), None))
    assert snapshot.save(Model(other=rows))
    monkeypatch.setattr(model, "load", lambda git_status=True: pytest.fail("built the model"))
    inside.fzf.reply(code=130)
    cli.main(["sidebar"])
    assert "shared" in opened(inside)["stdin"]


def test_a_new_sidebar_builds_the_model_when_the_one_shared_lacks_its_session(inside, tmp_path):
    """A new session's sidebar can start before a share has built a model with it in."""
    assert snapshot.save(Model(other=(Row(Session("shared", "", "/s"), None),)))
    seen = tmp_path / "seen.txt"
    (tmp_path / "bin" / "fzf").write_text(LANDS.format(python=sys.executable, seen=str(seen)))
    assert cli.main(["sidebar"]) == 130
    assert seen.read_text() == "pos(4)\n"


def test_without_a_shared_model_the_sidebar_builds_one_without_git_status(inside, monkeypatch):
    asked = []

    def load(git_status: bool = True) -> Model:
        asked.append(git_status)
        return fixture()

    monkeypatch.setattr(model, "load", load)
    inside.fzf.reply(code=130)
    cli.main(["sidebar"])
    assert asked == [False]


@pytest.mark.parametrize("code", [0, 1])
def test_fzf_ending_otherwise_ends_the_sidebar_quietly(inside, capsys, code):
    stubs = inside
    stubs.fzf.reply(code=code)
    assert cli.main(["sidebar"]) == code
    assert capsys.readouterr() == ("", "")
    assert not [call for call in stubs.tmux.calls() if call[0] == "switch-client"]


@pytest.mark.parametrize("env", [{}, {"TMUX": "/tmp/stub,1,0"}, {"TMUX_PANE": PANE}])
def test_outside_a_tmux_pane(stubs, monkeypatch, capsys, env):
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    assert cli.main(["sidebar"]) == 1
    assert capsys.readouterr() == ("", "switchboard: the sidebar only runs inside tmux\n")
    assert stubs.tmux.calls() == []
    assert stubs.fzf.calls() == []


def test_fzf_too_old(stubs, monkeypatch, capsys):
    monkeypatch.setenv("TMUX", "/tmp/stub,1,0")
    monkeypatch.setenv("TMUX_PANE", PANE)
    stubs.fzf.reply("0.58.1\n")
    assert cli.main(["sidebar"]) == 1
    message = "the sidebar needs fzf 0.59 or newer; found 0.58.1"
    assert capsys.readouterr().err == f"switchboard: {message}\n"


def test_redraw_rebuilds_the_list_and_keeps_folded_repos_folded(
    stubs, monkeypatch, sized, tmp_path
):
    folder = tmp_path / "cache"
    folder.mkdir()
    (folder / picker.MODEL).write_text(json.dumps(picker.render(fixture(), "", compact=True)))
    (folder / picker.FOLDED).write_text("[1]")
    alpha = Repo("/a", "alpha", "main", (worktree("alpha", "main", "/a", (1, "lead", "done")),))
    monkeypatch.setattr(model, "load", lambda git_status=True: Model((alpha, gadget(), widget())))
    monkeypatch.setenv("TMUX_PANE", PANE)
    stubs.tmux.answer("display-message", stdout="alpha\n")
    out = sidebar.redraw(str(folder))
    assert fields(items(out)) == [
        ("", "", "0", f"{OPEN} alpha"),
        ("alpha", "%1", "0", edged("│ main", FILL)),
        ("", "", "1", f"{OPEN} gadget"),
        ("gadget", "%3", "1", edged("│ main", FILL)),
        ("", "", "2", edged(f"{SHUT} W tools/widget", FILL)),
        gap(20 - 5 - 5),
        GADGET,
        W_MAIN,
    ]
    assert json.loads((folder / picker.FOLDED).read_text()) == [2]
    assert stubs.tmux.calls() == [["display-message", "-p", "-t", PANE, "#{session_name}"], VIEWING]


def test_redraw_runs_through_its_hidden_command(stubs, monkeypatch, tmp_path):
    """fzf's side of a poke: the reload command, with the folder from fzf's environment."""
    monkeypatch.setenv("TMUX_PANE", PANE)
    stubs.tmux.answer("*", code=1, stderr="no server running\n")
    out = sh(shlex.join([*SELF, "__redraw"]), SWITCHBOARD_SIDEBAR=str(tmp_path))
    assert items(out) == []
    assert json.loads((tmp_path / picker.MODEL).read_text()) == []


def test_redraw_from_a_fresh_folder_or_none(stubs, monkeypatch, sized, tmp_path):
    monkeypatch.setattr(model, "load", fixture)
    monkeypatch.setenv("TMUX_PANE", PANE)
    stubs.tmux.answer("display-message", stdout="w/main\n")
    assert fields(items(sidebar.redraw(str(tmp_path)))) == [*COMPACT, gap(20 - 9 - 3), GADGET]
    assert sidebar.redraw("") == ""


def land(folder: str, at: int, **env: str) -> str:
    """fzf's load binding, run as fzf runs it once a list lands, with the cursor on row `at`."""
    load = bindings(sidebar.fzf_args(folder))["load"].removeprefix("transform:")
    return sh(load, SWITCHBOARD_SIDEBAR=folder, FZF_POS=str(at), **env)


def moved(folder: str, at: int, count: int) -> int:
    """The cursor's row once a list of `count` items lands with it on row `at`, which fzf first
    cuts to the list's last."""
    at = min(at, count)
    actions = land(folder, at)
    return int(actions.removeprefix("pos(").removesuffix(")\n")) if actions else at


def poked(monkeypatch, folder: str, found: Model, at: int) -> tuple[list[tuple[str, ...]], int]:
    """fzf's side of a poke, with the cursor on row `at`: the items it reloads, and the cursor's
    row once they land."""
    monkeypatch.setattr(model, "load", lambda git_status=True: found)
    monkeypatch.setenv("FZF_POS", str(at))
    shown = fields(items(sidebar.redraw(folder)))
    return shown, moved(folder, at, len(shown))


def sessions(*named: tuple[str, int, str]) -> Model:
    """One repo with a session for each `(name, window, state)`, its lead agent in that window
    `done`, needing you, or `idle`."""
    turn = {"done": ("done",), "needs": ("working", ("lead",)), "idle": ("idle",)}
    found = (worktree(name, name, "/r", (n, "lead", *turn[state])) for name, n, state in named)
    return Model((Repo("/r", "r", "main", tuple(found)),))


@pytest.fixture
def folder(stubs, monkeypatch, sized, tmp_path) -> str:
    """The folder of session `a`'s sidebar."""
    monkeypatch.setenv("TMUX_PANE", PANE)
    stubs.tmux.answer("display-message", stdout="a\n")
    return str(tmp_path)


TWO = (("a", 1, "idle"), ("b", 2, "done"))
GROWN = (("a", 1, "idle"), ("a2", 5, "idle"), ("b", 2, "done"), ("c", 3, "needs"))


def test_the_cursor_keeps_its_card_or_row_when_a_card_and_a_row_arrive(folder, monkeypatch):
    shown, _ = poked(monkeypatch, folder, sessions(*TWO), 1)
    assert [item[:3] for item in shown[3:]] == [("", "", cards.GAP), ("b", "%2", "")]
    shown, at = poked(monkeypatch, folder, sessions(*GROWN), 5)
    assert (at, shown[at - 1][:3]) == (7, ("b", "%2", ""))
    shown, at = poked(monkeypatch, folder, sessions(("a0", 6, "idle"), *GROWN), 4)
    assert (at, shown[at - 1][:3]) == (5, ("b", "%2", "0"))


FOUR = (("a", 1, "idle"), ("b", 2, "done"), ("c", 3, "needs"), ("d", 4, "needs"))


@pytest.mark.parametrize(
    ("on", "resolved", "lands"),
    [
        (9, "b", ("d", "%4", "")),  # an older card goes: the cursor keeps its own
        (8, "c", ("d", "%4", "")),  # its card goes: the newer one that takes its place
        (9, "d", ("c", "%3", "")),  # the newest goes: the one before it
        (8, "bcd", ("d", "%4", "0")),  # no cards left: the list's last row
    ],
)
def test_a_card_resolving_leaves_the_cursor_on_the_nearest_card(
    folder, monkeypatch, on, resolved, lands
):
    shown, _ = poked(monkeypatch, folder, sessions(*FOUR), 1)
    assert [item[1] for item in shown[6:]] == ["%2", "%3", "%4"]
    left = [(name, n, "idle" if name in resolved else state) for name, n, state in FOUR]
    shown, at = poked(monkeypatch, folder, sessions(*left), on)
    assert shown[at - 1][:3] == lands


def test_a_header_keeps_the_cursor_by_its_title_when_a_repo_arrives_above(folder, monkeypatch):
    poked(monkeypatch, folder, fixture(), 1)
    alpha = Repo("/a", "alpha", "main", (worktree("alpha", "main", "/a"),))
    shown, at = poked(monkeypatch, folder, Model((alpha, gadget(), widget()), fixture().other), 3)
    assert (at, shown[at - 1][2:]) == (5, ("2", f"{OPEN} W tools/widget"))


def test_a_resize_keeps_the_cursor_on_its_card_or_the_nearest_shown(folder, monkeypatch):
    poked(monkeypatch, folder, sessions(*FOUR), 1)
    resize = bindings(sidebar.fzf_args(folder))["resize"].removeprefix("reload:")
    for on in (9, 7):
        short = fields(items(sh(resize, FZF_LINES="9", FZF_POS=str(on))))
        assert short[5:7] == [gap(0), ("", "", "", "+2 more")]
        at = moved(folder, on, len(short))
        assert short[at - 1][1] == "%4"
        sh(resize, FZF_POS=str(at))
        assert moved(folder, at, 9) == 9
    short = fields(items(sh(resize, FZF_LINES="9", FZF_POS="1")))
    moved(folder, 1, len(short))
    tall = fields(items(sh(resize, FZF_POS="7")))
    assert tall[moved(folder, 7, len(tall)) - 1][1] == "%2"


# An `fzf` that runs its load binding as fzf does once its input has landed, with the cursor on
# the first row, and keeps what it prints.
LANDS = """#!{python}
import os, subprocess, sys

if sys.argv[1:] == ["--version"]:
    print("0.59.0")
    sys.exit(0)
sys.stdin.read()
args = sys.argv[1:]
load = next(b for f, b in zip(args, args[1:]) if f == "--bind" and b.startswith("load:"))
env = {{**os.environ, "FZF_POS": "1"}}
out = subprocess.run(
    ["sh", "-c", load.removeprefix("load:transform:")], env=env, capture_output=True, text=True
)
with open({seen!r}, "w") as f:
    f.write(out.stdout + out.stderr)
sys.exit(130)
"""


def test_the_sidebar_hooks_the_focus_leaving_its_pane(inside):
    inside.fzf.reply(code=130)
    cli.main(["sidebar"])
    calls = inside.tmux.calls()
    (first,) = [call for call in calls if "set-hook" in call and "-u" not in call]
    hook = first[first.index("set-hook") :]
    assert first[: first.index("set-hook")] == [
        *("set-option", "-p", "-o", "-q", "-t", PANE, "@switchboard-sidebar", "starting", ";")
    ]
    assert hook[:5] == ["set-hook", "-p", "-t", PANE, "pane-focus-out"]
    command = shlex.split(hook[5])
    assert command[:2] == ["run-shell", "-b"]
    assert command[2] == picker.lasting("__blur", PANE)
    assert hook[6:] == [
        *(";", "set-hook", "-g", "after-select-layout[70]", sidebar.keeps()),
        *(";", "set-hook", "-g", "window-resized[70]", sidebar.holds()),
        *(";", "resize-pane", "-t", PANE, "-x", "32"),
    ]


def test_a_layout_that_moves_a_sidebar_has_it_broken_out_and_joined_back_on_the_left():
    command = shlex.split(sidebar.keeps())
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


def test_a_window_that_resizes_gives_its_sidebar_back_its_width():
    command = shlex.split(sidebar.holds())
    assert command[:2] == ["if-shell", "-F"]
    assert command[2] == "#{P:#{?#{&&:#{@switchboard-sidebar},#{!=:#{pane_width},32}},1,}}"
    found = "#{P:#{?#{@switchboard-sidebar},#{pane_id},}}"
    assert shlex.split(command[3]) == ["run-shell", "-C", f"resize-pane -t {found} -x 32"]
    assert len(command) == 4


def test_blur_asks_the_pane_s_fzf_to_park_its_cursor(stubs, listener):
    stubs.tmux.answer("show-options", stdout=f"{listener.port} k3y\n")
    assert cli.main(["__blur", PANE]) == 0
    assert stubs.tmux.calls() == [["show-options", "-p", "-v", "-t", PANE, "@switchboard-sidebar"]]
    (request,) = listener.requests(1)
    assert b"x-api-key: k3y\r\n" in request
    body = request.decode().partition("\r\n\r\n")[2]
    assert shlex.split(body.removeprefix("transform:")) == [*SELF, "__park"]


@pytest.mark.parametrize("tag", [sidebar.STARTING, ""])
def test_blur_before_fzf_listens_does_nothing(stubs, tag):
    stubs.tmux.answer("show-options", stdout=f"{tag}\n")
    sidebar.blur(PANE)
    assert len(stubs.tmux.calls()) == 1


def test_park_puts_the_cursor_on_the_current_session_s_row(folder, monkeypatch):
    poked(monkeypatch, folder, sessions(("z", 3, "idle"), *TWO), 1)
    land(folder, 1)
    assert sh(shlex.join([*SELF, "__park"]), SWITCHBOARD_SIDEBAR=folder, FZF_POS="4") == "pos(3)"


def test_park_puts_the_cursor_on_the_header_of_a_folded_current_session(folder, monkeypatch):
    poked(monkeypatch, folder, sessions(*TWO), 1)
    land(folder, 1)
    picker.fold(folder, "0")
    sidebar.rows(folder)
    land(folder, 1)
    monkeypatch.setenv("FZF_POS", "3")
    assert sidebar.park(folder) == "pos(1)"


def test_park_leaves_a_search_and_a_missing_session_alone(folder, monkeypatch):
    poked(monkeypatch, folder, sessions(*TWO), 1)
    land(folder, 1)
    monkeypatch.setenv("FZF_QUERY", "b")
    monkeypatch.setenv("FZF_INPUT_STATE", "enabled")
    assert sidebar.park(folder) == ""
    monkeypatch.delenv("FZF_INPUT_STATE")
    assert sidebar.park(folder) == "pos(2)"
    monkeypatch.setattr(attention, "current_session", lambda: "gone")
    assert sidebar.park(folder) == ""
    assert sidebar.park("") == ""


def test_the_first_draw_puts_the_cursor_on_the_current_session(inside, tmp_path):
    seen = tmp_path / "seen.txt"
    (tmp_path / "bin" / "fzf").write_text(LANDS.format(python=sys.executable, seen=str(seen)))
    assert cli.main(["sidebar"]) == 130
    assert seen.read_text() == "pos(4)\n"


def test_tab_keeps_the_cursor_on_the_folded_header_once_the_list_lands(folder, monkeypatch):
    poked(monkeypatch, folder, fixture(), 1)
    tab = bindings(sidebar.fzf_args(folder))["tab"].removeprefix("transform:")
    actions = sh(tab.replace("{3}", "'1'"), FZF_INPUT_STATE="hidden", FZF_POS="5")
    position, _, reload = actions.strip().partition("+reload:")
    assert position == "pos(3)"
    shown = fields(items(sh(reload, FZF_POS="3")))
    assert shown[moved(folder, 3, len(shown)) - 1] == SHUT_W


def test_a_list_moves_the_cursor_once_and_never_while_a_search_filters_it(folder, monkeypatch):
    poked(monkeypatch, folder, sessions(*TWO), 1)
    calm = sessions(("a0", 6, "idle"), ("a", 1, "idle"))
    monkeypatch.setattr(model, "load", lambda git_status=True: calm)
    monkeypatch.setenv("FZF_POS", "2")
    sidebar.redraw(folder)
    assert land(folder, 2, FZF_INPUT_STATE="enabled", FZF_QUERY="a") == ""
    assert land(folder, 2) == ""
    sidebar.redraw(folder)
    assert land(folder, 2, FZF_INPUT_STATE="hidden", FZF_QUERY="a") == "pos(2)\n"


X, Y, MORE, GAP = ("row", "x"), ("row", "y"), ("more",), (cards.GAP,)
C1, C3, C4 = ("card", "%1"), ("card", "%3"), ("card", "%4")


@pytest.mark.parametrize(
    ("new", "lands"),
    [
        ([X, GAP, C4], [C4, C4]),  # `+N more` and its card gone: the first card, the newest
        ([X, Y, GAP, C1, C3], [C1, C3]),  # `+N more` unfolds: the first card
        ([X, Y], [Y, Y]),  # no cards: the list's last row
    ],
)
def test_more_or_a_card_gone_moves_the_cursor_to_a_card_never_the_gap(new, lands):
    assert [new[n] for n in sidebar.steady([X, GAP, MORE, C3], new)[2:]] == lands


def test_a_row_gone_gives_the_cursor_the_next_row_else_the_one_before():
    old = [("head", "r"), X, Y, ("head", "s"), ("row", "z")]
    assert sidebar.steady(old, [("head", "r"), X, ("head", "s"), ("row", "z")])[2] == 2
    assert sidebar.steady(old, [("head", "r"), X])[2:] == [1, 1, 1]


def viewing(stubs, view: str = "agents", *clients: tuple[str, str]) -> None:
    """The shared view, and each client with the window it views, the sidebar's being `@1`."""
    lines = [f"@1\t{view}", *(f"{client}\t{window}" for client, window in clients)]
    stubs.tmux.answer(" ".join(VIEWING), stdout="".join(f"{line}\n" for line in lines))


AGENT_ITEMS = [
    ("w/main", "%1", "agent", "▲ w/main · claude\n  needs you"),
    ("gadget", "%3", "agent", "✓ gadget · claude\n  done"),
    ("w/feat/x", "%1", "agent", f"{FILL} w/feat/x · claude\n  working"),
    ("scratch", "%9", "agent", f"{DOT} scratch · claude\n  idle"),
    ("w/main", "%2", "agent", f"{DOT} w/main · teammate\n  idle"),
]


def test_the_agent_view_ranks_every_agent_with_no_cards(folder, monkeypatch, stubs):
    viewing(stubs)
    shown, at = poked(monkeypatch, folder, fixture(), 1)
    assert (shown, at) == (AGENT_ITEMS, 1)


def test_the_agent_view_marks_the_sidebars_own_session(stubs, monkeypatch, sized, tmp_path):
    monkeypatch.setenv("TMUX_PANE", PANE)
    stubs.tmux.answer("display-message", stdout="w/main\n")
    viewing(stubs)
    shown, _ = poked(monkeypatch, str(tmp_path), fixture(), 1)
    assert shown[0] == ("w/main", "%1", "agent", f"▲ {HERE} w/main · claude\n  needs you")


def test_with_no_agents_the_agent_view_says_so(folder, monkeypatch, stubs):
    viewing(stubs)
    shown, _ = poked(monkeypatch, folder, Model(), 1)
    assert shown == [("", "", "none", "no agents")]


def test_brackets_switch_views_with_the_cursor_on_the_top_agent_or_the_current_session(
    folder, monkeypatch, stubs
):
    shown, _ = poked(monkeypatch, folder, sessions(*TWO), 1)
    assert shown[1][:2] == ("a", "%1")
    key = bindings(sidebar.fzf_args(folder))["[,]"].removeprefix("transform:")
    assert shlex.split(key)[-2:] == ["__view0", folder]
    reload = sh(key, SWITCHBOARD_SIDEBAR=folder, TMUX_PANE=PANE).strip()
    assert reload == f"reload:{shlex.join([*SELF, '__rows0', folder])}"
    assert stubs.tmux.calls()[-1][:5] == ["set-option", "-g", "@switchboard-view", "agents", ";"]
    shown = fields(items(sh(reload.removeprefix("reload:"), FZF_POS="5")))
    assert [item[:3] for item in shown] == [("b", "%2", "agent"), ("a", "%1", "agent")]
    assert moved(folder, 5, len(shown)) == 1
    sidebar.view(folder)
    monkeypatch.setenv("FZF_POS", "2")
    shown = fields(items(sidebar.rows(folder)))
    assert shown[moved(folder, 2, len(shown)) - 1][:2] == ("a", "%1")


def test_a_redraw_follows_the_shared_view(folder, monkeypatch, stubs):
    poked(monkeypatch, folder, sessions(*TWO), 4)
    viewing(stubs)
    shown, at = poked(monkeypatch, folder, sessions(*TWO), 4)
    assert ([item[1] for item in shown], at) == (["%2", "%1"], 1)
    viewing(stubs, "tree")
    shown, at = poked(monkeypatch, folder, sessions(*TWO), 2)
    assert shown[at - 1][:2] == ("a", "%1")


def test_in_the_agent_view_the_cursor_keeps_its_agent_as_the_ranks_change(
    folder, monkeypatch, stubs
):
    viewing(stubs, "agents", ("/dev/ttys1", "@1"))
    shown, _ = poked(monkeypatch, folder, sessions(*TWO), 1)
    assert [item[1] for item in shown] == ["%2", "%1"]
    shown, at = poked(monkeypatch, folder, sessions(*GROWN), 2)
    assert [item[1] for item in shown] == ["%3", "%2", "%1", "%5"]
    assert shown[at - 1][:2] == ("a", "%1")


def test_an_agent_gone_gives_the_cursor_the_next_agent_else_the_top():
    old = [("agent", "%1"), ("agent", "%2"), ("agent", "%3")]
    assert sidebar.steady(old, [("agent", "%1"), ("agent", "%3")]) == [0, 1, 1]
    assert sidebar.steady(old, [("none",)]) == [0, 0, 0]


@pytest.mark.parametrize(("view", "lands"), [("agents", 1), ("tree", 2)])
def test_a_client_arriving_sends_the_agent_views_cursor_to_the_top(
    folder, monkeypatch, stubs, view, lands
):
    viewing(stubs, view, ("/dev/ttys1", "@1"), ("/dev/ttys2", "@2"))
    poked(monkeypatch, folder, sessions(*TWO), 1)
    poked(monkeypatch, folder, sessions(*TWO), 2)
    viewing(stubs, view, ("/dev/ttys1", "@1"), ("/dev/ttys2", "@1"))
    _, at = poked(monkeypatch, folder, sessions(*TWO), 2)
    assert at == lands
    _, at = poked(monkeypatch, folder, sessions(*TWO), 2)
    assert at == 2


def test_a_client_leaving_moves_nothing(folder, monkeypatch, stubs):
    viewing(stubs, "agents", ("/dev/ttys1", "@1"), ("/dev/ttys2", "@1"))
    poked(monkeypatch, folder, sessions(*TWO), 1)
    viewing(stubs, "agents", ("/dev/ttys1", "@1"))
    _, at = poked(monkeypatch, folder, sessions(*TWO), 2)
    assert at == 2


def test_a_sidebar_opened_in_the_agent_view_starts_on_the_top_row(inside, tmp_path):
    viewing(inside)
    seen = tmp_path / "seen.txt"
    (tmp_path / "bin" / "fzf").write_text(LANDS.format(python=sys.executable, seen=str(seen)))
    assert cli.main(["sidebar"]) == 130
    assert seen.read_text() == "pos(1)\n"


def test_tab_on_an_agent_folds_nothing(folder):
    assert picker.fold(folder, "agent", read0=True) == ""


class Listener:
    """A local port that keeps whatever each connection sends."""

    def __init__(self):
        self.server = socket.create_server(("127.0.0.1", 0))
        self.port = self.server.getsockname()[1]
        self.received: list[bytes] = []
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self):
        while True:
            try:
                conn, _ = self.server.accept()
            except OSError:
                return
            with conn:
                data = b""
                while chunk := conn.recv(4096):
                    data += chunk
                self.received.append(data)

    def requests(self, count: int) -> list[bytes]:
        deadline = time.monotonic() + 5
        while len(self.received) < count and time.monotonic() < deadline:
            time.sleep(0.01)
        return self.received

    def close(self):
        self.server.close()


@pytest.fixture
def listener():
    found = Listener()
    yield found
    found.close()


def dead_port() -> int:
    with socket.create_server(("127.0.0.1", 0)) as server:
        return server.getsockname()[1]


def test_settle_starts_a_process_of_its_own_and_returns_at_once(stubs, monkeypatch):
    started = []
    monkeypatch.setenv("TMUX", "/tmp/stub,1,0")
    monkeypatch.setattr(subprocess, "Popen", lambda args, **how: started.append((args, how)))
    sidebar.settle(PANE)
    ((args, how),) = started
    assert args == [*SELF, "__settle", PANE, snapshot.marked()]
    assert how["start_new_session"] is True
    assert {how[name] for name in ("stdin", "stdout", "stderr")} == {subprocess.DEVNULL}


def test_only_the_last_of_quick_moves_redraws_the_other_sidebars_the_viewed_first(
    stubs, monkeypatch
):
    poked = []
    monkeypatch.setenv("TMUX", "/tmp/stub,1,0")
    monkeypatch.setattr(sidebar, "SETTLE", 0)
    monkeypatch.setattr(sidebar, "poke", lambda endpoints, shared: poked.extend(endpoints))
    line = "s\t0\t0\t{}\tfzf" + "\t" * 10 + "{}\t{}\t\n"
    listed = line.format("%5", "1 own", 1) + line.format("%7", "3 away", 0)
    stubs.tmux.answer("list-panes", stdout=listed + line.format("%6", "2 key", 1))
    first = snapshot.mark()
    last = snapshot.mark()
    sidebar.settled(PANE, first)
    assert poked == []
    sidebar.settled(PANE, last)
    assert poked == ["2 key", "3 away"]


def test_settle_is_a_sidebar_binding():
    assert "__settle" in cli.SIDEBAR_BINDINGS


def test_poke_posts_a_reload_with_the_api_key(listener):
    sidebar.poke([f"{listener.port} k3y"])
    (request,) = listener.requests(1)
    head, _, body = request.decode().partition("\r\n\r\n")
    first, *headers = head.split("\r\n")
    assert first == "POST / HTTP/1.1"
    assert "x-api-key: k3y" in headers
    assert f"content-length: {len(body.encode())}" in headers
    assert shlex.split(body.removeprefix("reload:")) == [*SELF, "__redraw"]


def test_poke_skips_dead_and_broken_endpoints_without_waiting(listener):
    start = time.perf_counter()
    endpoints = [f"{dead_port()} k", "", "junk", sidebar.STARTING, "99999 k", "-1 k"]
    sidebar.poke([*endpoints, f"{listener.port} k"])
    assert time.perf_counter() - start < 1
    assert len(listener.requests(1)) == 1


def pane_line(n: int, endpoint: str, viewed: str = "1", session: str = "w/main") -> str:
    return f"{session}\t0\t{n}\t%{n}\tfzf{chr(9) * 10}{endpoint}\t{viewed}\t\n"


def panes(stubs, *sidebars: str, viewed: str = "1") -> None:
    """A done agent, and a pane for each of `sidebars`, viewed by a client unless `viewed` is 0."""
    agent = "w/main\t0\t0\t%9\tclaude\tlead\tdone\t\t0\tclaude\t\t\t\t\t\t1\t\n"
    stubs.tmux.answer("list-sessions", stdout="w/main\t\t/w\t0\t\nother\t\t/o\t0\t\n")
    rows = (pane_line(n, endpoint, viewed) for n, endpoint in enumerate(sidebars))
    stubs.tmux.answer("list-panes", stdout=agent + "".join(rows))


SHARE = ["run-shell", "-b", shlex.join([*SELF, "__share"])]


@pytest.mark.parametrize("viewed", ["1", "0"])
def test_refresh_shares_in_the_background_with_any_sidebar_open(stubs, monkeypatch, viewed):
    poked = []
    monkeypatch.setattr(sidebar, "poke", poked.append)
    panes(stubs, "4000 a", "", viewed=viewed)
    attention.refresh()
    assert stubs.tmux.calls()[-1][-len(SHARE) :] == SHARE
    assert poked == []


def test_seen_shares_too(stubs):
    panes(stubs, "4000 a")
    attention.seen("w/main")
    assert stubs.tmux.calls()[-1][-len(SHARE) :] == SHARE


def test_refresh_shares_nothing_with_only_a_sidebar_starting(stubs):
    panes(stubs, sidebar.STARTING)
    attention.refresh()
    assert all(SHARE[0] not in call for call in stubs.tmux.calls())


def sidebar_pane(pane: str, endpoint: str, viewed: bool = True, session: str = "s") -> Pane:
    return Pane(session, 0, pane, "fzf", sidebar=endpoint, viewed=viewed)


def test_wake_gives_the_viewed_sidebars_then_the_rest():
    found = [
        Pane("s", 0, "%1", "claude", "lead", "done", viewed=True),
        sidebar_pane("%3", "4100 b", viewed=False),
        sidebar_pane("%2", "4000 a"),
        sidebar_pane("%5", "4300 own"),
        sidebar_pane("%6", "starting"),
        sidebar_pane("%7", "4400 linked", viewed=False, session="one"),
        sidebar_pane("%7", "4400 linked", session="two"),
        sidebar_pane("%7", "4400 linked", viewed=False, session="three"),
    ]
    assert sidebar.wake(found, own="%5") == (["4000 a", "4400 linked"], ["4100 b"])


def test_share_builds_once_and_pokes_the_viewed_sidebars_first(stubs, monkeypatch):
    built, poked, slept = [], [], []
    real = model.build
    monkeypatch.setattr(model, "build", lambda *a, **kw: built.append(kw) or real(*a, **kw))
    monkeypatch.setattr(
        sidebar, "poke", lambda endpoints, shared: poked.append((endpoints, shared))
    )
    monkeypatch.setattr(sidebar.time, "sleep", lambda s: slept.append(len(poked)))
    panes(stubs, "4000 a", "4100 b")
    stubs.tmux.answer(
        "list-panes",
        stdout="w/main\t0\t0\t%9\tclaude\tlead\tdone\t\t0\tclaude\t\t\t\t\t\t1\t\n"
        + pane_line(1, "4100 away", "0", "other")
        + pane_line(2, "4000 seen"),
    )
    sidebar.share()
    assert built == [{"git_status": False}]
    ((first, shared), (then, again)) = poked
    assert (first, then, slept) == (["4000 seen"], ["4100 away"], [1])
    assert shared == again == snapshot.saved()
    found = snapshot.load(shared)
    assert [row.session.name for row in found.other] == ["other", "w/main"]
    assert [agent.id for agent in found.other[1].agents] == ["%9"]


def test_share_waits_for_nothing_when_no_client_views_a_sidebar(stubs, monkeypatch):
    poked = []
    monkeypatch.setattr(sidebar, "poke", lambda endpoints, shared: poked.append(endpoints))
    monkeypatch.setattr(sidebar.time, "sleep", lambda s: pytest.fail("waited"))
    panes(stubs, "4000 a", viewed="0")
    sidebar.share()
    assert poked == [[], ["4000 a"]]


def test_share_with_no_sidebar_builds_nothing(stubs, monkeypatch):
    monkeypatch.setattr(model, "build", lambda *a, **kw: pytest.fail("built"))
    panes(stubs, "", sidebar.STARTING)
    sidebar.share()


def test_a_nudge_redraws_from_the_last_shared_model(stubs, monkeypatch):
    poked = []
    monkeypatch.setattr(
        sidebar, "poke", lambda endpoints, shared: poked.append((endpoints, shared))
    )
    panes(stubs, "4000 own", "4100 b", viewed="0")
    sidebar.nudge("%0")
    assert poked == [(["4100 b"], "")]
    shared = snapshot.save(Model())
    sidebar.nudge("%0")
    assert poked[-1] == (["4100 b"], shared)


def test_poke_names_the_shared_model(listener):
    sidebar.poke([f"{listener.port} k"], "/run/x y.model")
    (request,) = listener.requests(1)
    body = request.decode().partition("\r\n\r\n")[2]
    assert shlex.split(body.removeprefix("reload:")) == [*SELF, "__redraw", "/run/x y.model"]


def test_redraw_from_the_shared_model_reads_no_sessions_and_keeps_the_users_order(
    stubs, monkeypatch, sized, tmp_path
):
    monkeypatch.setattr(model, "load", lambda git_status=True: pytest.fail("built the model again"))
    monkeypatch.setenv("TMUX_PANE", PANE)
    stubs.tmux.answer("display-message", stdout="w/main\n")
    plain_order = Model((gadget(), widget()))
    shared = snapshot.save(plain_order)
    moved = []
    monkeypatch.setattr(model, "ordered", lambda found: moved.append(found) or found)
    folder = tmp_path / "cache"
    folder.mkdir()
    sidebar.redraw(str(folder), shared)
    assert moved == [plain_order]
    assert "list-sessions" not in [call[0] for call in stubs.tmux.calls()]


def test_redraw_builds_the_model_when_the_shared_one_is_gone(stubs, monkeypatch, sized, tmp_path):
    monkeypatch.setattr(model, "load", fixture)
    monkeypatch.setenv("TMUX_PANE", PANE)
    stubs.tmux.answer("display-message", stdout="w/main\n")
    out = sidebar.redraw(str(tmp_path), str(tmp_path / "gone.model"))
    assert fields(items(out)) == [*COMPACT, gap(20 - 9 - 3), GADGET]


def test_refresh_without_a_sidebar_does_no_more(stubs, monkeypatch):
    poked = []
    monkeypatch.setattr(sidebar, "poke", poked.append)
    panes(stubs, "", "")
    attention.refresh()
    assert poked == []
    assert [call[0] for call in stubs.tmux.calls()] == ["list-sessions", "list-panes", "set-option"]


def test_a_dead_sidebar_leaves_refresh_and_the_hook_silent(stubs):
    panes(stubs, f"{dead_port()} k", "junk")
    stubs.tmux.answer(
        "display-message", stdout="w/main\tlead\tworking\t\t\t\t\n/dev/ttys001\t\telsewhere\n"
    )
    for args, stdin in ((["refresh"], ""), (["hook", "Stop"], '{"hook_event_name": "Stop"}')):
        start = time.perf_counter()
        result = subprocess.run(
            [SCRIPT, *args],
            input=stdin,
            capture_output=True,
            text=True,
            timeout=30,
            env={**os.environ, "TMUX_PANE": "%9"},
        )
        assert (result.returncode, result.stdout, result.stderr) == (0, "", "")
        assert time.perf_counter() - start < 3
    assert [call[0] for call in stubs.tmux.calls()].count("list-panes") == 2


LIST = [
    "list-panes",
    "-F",
    "#{pane_id}\t#{@switchboard-sidebar}\t#{@switchboard-layout}\t#{window_layout}"
    "\t#{@switchboard-pinned}",
    "-t",
]
LAUNCH = ["sh", "-c", f"{picker.lasting('sidebar')}; exit"]
SPLIT = ["split-window", "-hbf", "-l", "32", "-P", "-F", "#{pane_id}", "-t"]


def home() -> list[str]:
    return ["-c", str(Path.home())]


def layout(*panes: dict, w: int = 40) -> str:
    """A tmux 3.8 layout of `panes` side by side, each `w` wide."""
    cells = [
        {"t": "p", "w": w, "h": 40, "x": (w + 1) * n, "y": 0, **p} for n, p in enumerate(panes)
    ]
    return json.dumps({"V": 2, "L": {"t": "h", "w": 120, "h": 40, "x": 0, "y": 0, "c": cells}})


BEFORE = layout({"I": PANE, "a": True}, {"I": "%6", "l": 0})
TAG = [
    *("set-option", "-p", "-t", "%8", "@switchboard-layout", BEFORE, ";"),
    *("set-option", "-p", "-o", "-q", "-t", "%8", "@switchboard-sidebar", "starting"),
]


@pytest.fixture
def window(stubs, monkeypatch):
    """Inside tmux in pane %5, in a window with another pane and no sidebar."""
    monkeypatch.setenv("TMUX", "/tmp/stub,1,0")
    monkeypatch.setenv("TMUX_PANE", PANE)
    stubs.tmux.answer("list-panes", stdout=f"{PANE}\t\t\t{BEFORE}\n%6\t\t\t{BEFORE}\n")
    stubs.tmux.answer("split-window", stdout="%8\n")
    return stubs


def test_toggle_opens_a_sidebar_down_the_left_and_tags_it_quietly(window, capsys):
    """Its tag, and the window's layout before it, for closing it to put back."""
    assert cli.main(["sidebar", "--toggle"]) == 0
    assert capsys.readouterr() == ("", "")
    assert window.tmux.calls() == [[*LIST, PANE], [*SPLIT, PANE, *home(), *LAUNCH], TAG]


NOW = layout({"I": "%8", "a": True}, {"I": PANE, "l": 1}, {"I": "%6", "l": 0}, w=26)
AFTER = layout({"I": PANE, "l": 0}, {"I": "%6", "a": True}, w=30)


def closing(saved: str) -> str:
    return f"%8\tstarting\t{saved}\t{NOW}\n{PANE}\t\t\t{NOW}\n%6\t\t\t{NOW}\n"


def kill(sidebar: str) -> list[str]:
    """Closes it, and asks for the layout, focus and last-pane history tmux leaves without it."""
    return [
        "kill-pane",
        "-t",
        sidebar,
        ";",
        "display-message",
        "-p",
        "-t",
        PANE,
        "#{window_layout}",
    ]


@pytest.mark.parametrize("tag", [sidebar.STARTING, "53122 k3y"])
def test_toggle_closes_the_sidebar_in_its_window(window, capsys, tag):
    window.tmux.answer("list-panes", stdout=f"%3\t{tag}\t\t{NOW}\n{PANE}\t\t\t{NOW}\n")
    assert cli.main(["sidebar", "--toggle"]) == 0
    assert capsys.readouterr() == ("", "")
    assert window.tmux.calls() == [[*LIST, PANE], kill("%3")]


def test_closing_puts_back_the_widths_it_took_but_keeps_the_focus(window, capsys):
    """The layout from before it opened, with the focus and last-pane history tmux leaves once it
    has closed, which moves the focus off a sidebar that had it."""
    window.tmux.answer("list-panes", stdout=closing(BEFORE))
    window.tmux.answer("kill-pane", stdout=AFTER + "\n")
    assert cli.main(["sidebar", "--toggle", "%8"]) == 0
    assert capsys.readouterr() == ("", "")
    restored = json.loads(window.tmux.calls()[2][-1])
    assert window.tmux.calls()[1:] == [
        kill("%8"),
        ["select-layout", "-t", PANE, json.dumps(restored, separators=(",", ":"))],
    ]
    assert restored == json.loads(layout({"I": PANE, "l": 0}, {"I": "%6", "a": True}))


@pytest.mark.parametrize("saved", ["", "not a layout", "{}"])
def test_closing_without_a_layout_to_put_back_only_closes(window, saved):
    window.tmux.answer("list-panes", stdout=closing(saved))
    window.tmux.answer("kill-pane", stdout=AFTER + "\n")
    assert cli.main(["sidebar", "--toggle"]) == 0
    assert window.tmux.calls()[1:] == [kill("%8")]


def test_a_layout_that_no_longer_fits_is_left_alone(window, capsys):
    """tmux refuses a layout whose panes have changed since."""
    window.tmux.answer("list-panes", stdout=closing(BEFORE))
    window.tmux.answer("kill-pane", stdout=AFTER + "\n")
    window.tmux.answer("select-layout", code=1, stderr="have 3 panes but need 2\n")
    assert cli.main(["sidebar", "--toggle"]) == 0
    assert capsys.readouterr() == ("", "")


def test_toggle_takes_the_pane_from_a_key_binding(window, monkeypatch):
    """`run-shell` sets `$TMUX` but not `$TMUX_PANE`, so the binding passes `#{pane_id}`."""
    monkeypatch.delenv("TMUX_PANE")
    assert cli.main(["sidebar", "--toggle", "%2"]) == 0
    assert window.tmux.calls() == [[*LIST, "%2"], [*SPLIT, "%2", *home(), *LAUNCH], TAG]


def test_a_failed_split_tags_nothing(window, capsys):
    window.tmux.answer("split-window", code=1, stderr="no space for new pane\n")
    assert cli.main(["sidebar", "--toggle"]) == 1
    assert capsys.readouterr() == ("", "switchboard: can't open the sidebar\n")
    assert window.tmux.calls() == [[*LIST, PANE], [*SPLIT, PANE, *home(), *LAUNCH]]


def test_toggle_reports_a_pane_it_cant_find_or_close(window, capsys):
    window.tmux.answer("list-panes", code=1, stderr="can't find pane: %2\n")
    assert cli.main(["sidebar", "--toggle", "%2"]) == 1
    assert capsys.readouterr().err == "switchboard: can't find pane %2\n"
    window.tmux.answer("list-panes", stdout="%3\tstarting\n")
    window.tmux.answer("kill-pane", code=1)
    assert cli.main(["sidebar", "--toggle"]) == 1
    assert capsys.readouterr().err == "switchboard: can't close the sidebar\n"


@pytest.mark.parametrize(
    ("env", "args"), [({}, []), ({"TMUX_PANE": PANE}, []), ({}, ["%2"]), ({"TMUX": "/s,1,0"}, [])]
)
def test_toggle_outside_tmux(stubs, monkeypatch, capsys, env, args):
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    assert cli.main(["sidebar", "--toggle", *args]) == 1
    assert capsys.readouterr() == ("", "switchboard: the sidebar only runs inside tmux\n")
    assert stubs.tmux.calls() == []


def test_the_new_pane_runs_the_sidebar_and_ends_with_it(window):
    """By the same executable, under a shell that stays its parent, as tmux-resurrect saves it."""
    cli.main(["sidebar", "--toggle"])
    launch = window.tmux.calls()[1][-3:]
    window.fzf.reply("0.59.0\n")
    window.fzf.reply(code=130)
    result = subprocess.run(launch, capture_output=True, text=True, timeout=30, env=os.environ)
    assert (result.returncode, result.stderr) == (130, "")
    assert "--listen=127.0.0.1:0" in window.fzf.calls()[1]["args"]


@pytest.mark.parametrize(
    ("launched", "now", "restarts"),
    [
        ("dark", "light", True),
        ("light", "dark", True),
        ("dark", "dark", False),
        ("", "light", False),
        ("dark", "", False),
    ],
)
def test_a_sidebar_starts_again_only_when_the_theme_has_moved(launched, now, restarts):
    """A sidebar from before this recorded no theme, and keeps reloading."""
    assert sidebar.restarts(launched, now) is restarts


def themed(monkeypatch, now: str) -> Path:
    """The theme found from now on, through theme-monitor's trigger file."""
    monkeypatch.delenv("SWITCHBOARD_THEME")
    trigger = Path(os.environ["XDG_DATA_HOME"], "theme-monitor", "theme-change.trigger")
    trigger.parent.mkdir(parents=True, exist_ok=True)
    trigger.write_text(f"{now}\n")
    return trigger


@pytest.mark.parametrize(("now", "restarts"), [("light", True), ("dark", False)])
def test_a_poke_redraws_then_asks_fzf_to_start_again_if_the_theme_moved(
    folder, monkeypatch, capsys, listener, now, restarts
):
    """fzf's side of a poke: the list in the theme found now, then, when fzf started in another,
    an ask to become `__restart`, which ends it for the sidebar to start again."""
    themed(monkeypatch, now)
    monkeypatch.setattr(model, "load", fixture)
    for name, value in (
        (sidebar.FOLDER, folder),
        (sidebar.LAUNCHED, "dark"),
        ("FZF_PORT", str(listener.port)),
        ("FZF_API_KEY", "k3y"),
    ):
        monkeypatch.setenv(name, value)
    assert cli.main(["__redraw"]) == 0
    red = "38;2;210;15;57" if now == "light" else RED
    assert esc(red, FILL) in capsys.readouterr().out
    if not restarts:
        time.sleep(0.2)
        assert listener.received == []
        return
    (request,) = listener.requests(1)
    head, _, body = request.decode().partition("\r\n\r\n")
    assert "x-api-key: k3y" in head.split("\r\n")
    assert shlex.split(body.removeprefix("become:")) == [*SELF, "__restart"]


def test_restart_keeps_the_cursor_s_item_for_the_next_fzf(tmp_path, monkeypatch):
    shown = tmp_path / sidebar.SHOWN
    shown.write_text(json.dumps([["head", "r"], ["row", "a"], ["row", "b"]]))
    monkeypatch.setenv(sidebar.FOLDER, str(tmp_path))
    monkeypatch.setenv("FZF_POS", "3")
    started = restarting(monkeypatch)
    assert cli.main(["__restart"]) == 0
    assert json.loads(shown.read_text()) == [["row", "b"]]
    assert started == [(str(tmp_path), "k3y")]


def restarting(monkeypatch) -> list[tuple[str, str]]:
    """Each folder and key `__restart` starts the sidebar again with, in the current session."""
    started: list[tuple[str, str]] = []
    monkeypatch.setenv("FZF_API_KEY", "k3y")
    monkeypatch.setattr(sidebar.os, "environ", {**os.environ, "TMUX_PANE": ""})
    monkeypatch.setattr(
        sidebar, "_start", lambda folder, current, key: started.append((folder, key)) or 0
    )
    return started


@pytest.mark.parametrize(
    "env",
    [{"FZF_INPUT_STATE": "enabled", "FZF_QUERY": "x", "FZF_POS": "1"}, {"FZF_POS": "9"}, {}],
)
def test_restart_without_a_row_to_keep_still_ends_fzf(tmp_path, monkeypatch, env):
    shown = tmp_path / sidebar.SHOWN
    before = json.dumps([["row", "a"], ["row", "b"]])
    shown.write_text(before)
    monkeypatch.setenv(sidebar.FOLDER, str(tmp_path))
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    started = restarting(monkeypatch)
    assert cli.main(["__restart"]) == 0
    assert shown.read_text() == before
    assert started == [(str(tmp_path), "k3y")]


# An `fzf` whose first run sees the theme change and ends as `__restart` would, keeping
# `w/feat/x` under the cursor, and whose second is closed. Each keeps what the sidebar gave it.
RESTARTING = """#!{python}
import json, os, sys

if sys.argv[1:] == ["--version"]:
    print("0.59.0")
    sys.exit(0)
folder = os.environ["SWITCHBOARD_SIDEBAR"]
with open(os.path.join(folder, "moves")) as moves:
    first = moves.readline().strip()
seen = {{
    "env": {{name: os.environ.get(name, "") for name in {names!r}}},
    "folder": folder,
    "first": first,
    "stdin": sys.stdin.read(),
}}
with open({log!r}, "a") as log:
    log.write(json.dumps(seen) + "\\n")
with open({log!r}) as log:
    if sum(1 for _ in log) > 1:
        sys.exit(130)
with open({trigger!r}, "w") as trigger:
    trigger.write("light\\n")
with open(os.path.join(folder, "shown.json"), "w") as shown:
    json.dump([["row", "w/feat/x"]], shown)
sys.exit({restart})
"""


def test_the_sidebar_starts_fzf_again_in_the_new_theme_keeping_its_folder(
    inside, monkeypatch, tmp_path
):
    trigger = themed(monkeypatch, "dark")
    log = tmp_path / "launches.jsonl"
    spy = RESTARTING.format(
        python=sys.executable,
        log=str(log),
        trigger=str(trigger),
        restart=BECOME,
        names=(sidebar.LAUNCHED, "FZF_API_KEY"),
    )
    (tmp_path / "bin" / "fzf").write_text(spy)
    assert cli.main(["sidebar"]) == 130
    first, second = (json.loads(line) for line in log.read_text().splitlines())
    assert [launch["env"][sidebar.LAUNCHED] for launch in (first, second)] == ["dark", "light"]
    assert first["env"]["FZF_API_KEY"] == second["env"]["FZF_API_KEY"]
    assert first["folder"] == second["folder"]
    assert esc(RED, FILL) in first["stdin"]
    assert esc("38;2;210;15;57", FILL) in second["stdin"]
    rows = [item[0] for item in COMPACT]
    assert first["first"] == f"pos({rows.index('w/main') + 1})"
    assert second["first"] == f"pos({rows.index('w/feat/x') + 1})"


def test_a_groups_divider_and_the_closing_rule_reach_the_edge(tmp_path, sized):
    tools = Group("tools", "T")
    found = fixture()
    gadget, widget = found.repos
    widget = dataclasses.replace(widget, label=Label("W", "widget", tools))
    groups = picker.render(Model((widget, gadget)), "", compact=True)
    (tmp_path / picker.MODEL).write_text(json.dumps(groups))
    shown = fields(items(sidebar.rows(str(tmp_path))))
    assert shown[0] == ("", "", "0", f"{OPEN} T tools " + "─" * (WIDTH - 1 - 10))
    assert ("", "", "rule", "─" * (WIDTH - 1)) in shown
    (tmp_path / picker.FOLDED).write_text("[0]")
    assert fields(items(sidebar.rows(str(tmp_path))))[0] == (
        "",
        "",
        "0",
        f"{SHUT} T tools " + "─" * (WIDTH - 1 - 12) + f" {FILL}",
    )


def test_shift_j_moves_the_highlighted_repo_and_reloads_from_the_cache(
    stubs, monkeypatch, sized, tmp_path
):
    """fzf's side, done by hand: J on the first header, then the reload it asks for, whose load
    binding keeps the cursor on the repo."""
    monkeypatch.setattr(model, "load", fixture)
    monkeypatch.setenv("TMUX_PANE", PANE)
    stubs.tmux.answer("display-message", stdout="w/main\n")
    before = fields(items(sidebar.redraw(str(tmp_path))))
    land(str(tmp_path), 1)
    heads = [item[3] for item in before if item[0] == "" and item[2].isdecimal()]
    move = bindings(sidebar.fzf_args(str(tmp_path)))["J"].removeprefix("transform:")
    assert shlex.split(move) == [*SELF, "__move0", str(tmp_path), "1"]
    actions = sh(move, FZF_POS="1", FZF_INPUT_STATE="hidden").strip()
    assert shlex.split(actions.removeprefix("reload:")) == ["cat", str(tmp_path / sidebar.MOVED)]
    after = fields(items(sh(actions.removeprefix("reload:"))))
    moved = [item[3] for item in after if item[0] == "" and item[2].isdecimal()]
    assert moved[:2] == heads[1::-1]
    assert sidebar._key("\t".join(after[0]), picker.cached(str(tmp_path))[0])[0] == sidebar.HEAD


def test_a_quick_second_j_moves_the_same_repo_again_before_the_first_list_lands(
    stubs, monkeypatch, sized, tmp_path
):
    """fzf still shows the list from before the first move, with the cursor on the repo's old
    row, so the second J is for that repo too, not for the one that has taken its row."""
    hammer = Repo("/h/.git", "hammer", "main", (worktree("hammer", "main", "/h"),))
    three = Model((gadget(), hammer, widget()))
    monkeypatch.setattr(model, "load", lambda git_status=True: three)
    monkeypatch.setenv("TMUX_PANE", PANE)
    stubs.tmux.answer("display-message", stdout="w/main\n")
    folder = str(tmp_path)
    sidebar.redraw(folder)
    land(folder, 1)
    move = bindings(sidebar.fzf_args(folder))["J"].removeprefix("transform:")
    actions = sh(move, FZF_POS="1", FZF_INPUT_STATE="hidden").strip()
    sh(actions.removeprefix("reload:"), FZF_POS="1")
    sh(move, FZF_POS="1", FZF_INPUT_STATE="hidden")
    repos = [g["title"] for g in picker.cached(folder)[0] if g["item"][0] == "repo"]
    assert repos == ["hammer", "tools/widget", "gadget"]


def test_the_sidebar_s_search_holds_j_and_k_capitals_too():
    keys = bindings(sidebar.fzf_args("/f"))
    assert keys["/"] == f"show-input+clear-query+unbind({HELD})"
    assert shlex.split(keys["K"].removeprefix("transform:")) == [*SELF, "__move0", "/f", "-1"]


@pytest.mark.parametrize(
    ("at", "step", "typed", "out"),
    [
        ("1", 1, "", "pos(2)\n"),
        ("2", 1, "", "pos(4)\n"),
        ("5", 1, "", "pos(11)\n"),
        ("11", -1, "", "pos(5)\n"),
        ("1", 1, "3", "pos(5)\n"),
        ("11", 1, "", "\n"),
    ],
)
def test_ctrl_d_and_ctrl_u_jump_to_rows_and_cards_whose_agent_isnt_idle(
    stubs, monkeypatch, sized, tmp_path, at, step, typed, out
):
    """fzf's side: `scratch`'s idle agent, the gap and the headers are passed over."""
    monkeypatch.setattr(model, "load", fixture)
    monkeypatch.setenv("TMUX_PANE", PANE)
    stubs.tmux.answer("display-message", stdout="w/main\n")
    folder = str(tmp_path)
    sidebar.redraw(folder)
    land(folder, 1)
    if typed:
        (tmp_path / picker.COUNT).write_text(typed)
    keys = bindings(sidebar.fzf_args(folder))
    jump = keys["ctrl-d" if step > 0 else "ctrl-u"].removeprefix("transform:")
    assert shlex.split(jump)[-3:] == ["__jump0", folder, str(step)]
    assert sh(jump, FZF_POS=at, FZF_INPUT_STATE="hidden") == out
    assert not (tmp_path / picker.COUNT).exists()


def test_enter_drops_a_count(stubs, monkeypatch, sized, tmp_path):
    monkeypatch.setattr(model, "load", fixture)
    monkeypatch.setenv("TMUX_PANE", PANE)
    monkeypatch.setenv(sidebar.FOLDER, str(tmp_path))
    stubs.tmux.answer("display-message", stdout="w/main\n")
    sidebar.redraw(str(tmp_path))
    (tmp_path / picker.COUNT).write_text("3")
    sidebar.switch("gadget", "%3")
    assert not (tmp_path / picker.COUNT).exists()
