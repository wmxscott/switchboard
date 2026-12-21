"""The agent view: its entries, the picker's lines and the sidebar's items, and the shared view."""

from __future__ import annotations

import re

import pytest

from switchboard import roster, sidebar, tmux
from switchboard.git import Worktree
from switchboard.model import Model, Repo, Row
from switchboard.roster import Entry
from switchboard.tmux import Pane, Session

DOT, FILL, HERE = "", "", ""
TEXT, SUBTEXT = "38;2;202;211;245", "38;2;165;173;203"
RED, GREEN, PEACH, BOLD_GREEN = (
    "38;2;237;135;150",
    "38;2;166;218;149",
    "38;2;245;169;127",
    "1;38;2;166;218;149",
)


@pytest.fixture(autouse=True)
def dark(monkeypatch):
    monkeypatch.setenv("SWITCHBOARD_THEME", "dark")


def esc(code: str, text: str) -> str:
    return f"\x1b[{code}m{text}\x1b[0m"


def plain(text: str) -> str:
    return re.sub(r"\x1b\[[0-9;]*m", "", text)


def fields(lines) -> list[tuple[str, ...]]:
    return [tuple(plain(line).split("\t")) for line in lines]


def fixture() -> Model:
    def row(name: str, *panes: Pane) -> Row:
        return Row(Session(name, "", f"/src/{name}"), Worktree(f"/src/{name}", name, "/w"), panes)

    widget = Repo(
        "/w/.bare",
        "widget",
        "main",
        (
            row(
                "w/main",
                Pane("w/main", 1, "%1", "claude", "lead", "working", at=5, task="fix the test"),
                Pane("w/main", 2, "%2", "node", "teammate", "idle", at=1),
            ),
            row(
                "w/fix",
                Pane(
                    "w/fix",
                    1,
                    "%3",
                    "claude",
                    "lead",
                    "working",
                    ("a", "b"),
                    reasons=(("a", "run: ls"), ("b", "asks: keep it?")),
                    card_at=20,
                ),
            ),
        ),
    )
    other = (
        Row(
            Session("scratch", "", "/tmp"),
            None,
            (Pane("scratch", 4, "%9", "codex", "lead", "done", card_at=10, agent="codex"),),
        ),
        Row(Session("home", "", "/home"), None),
    )
    return Model((widget,), other)


ENTRIES = [
    Entry("w/fix", "%3", "needs", 2, "claude", "asks: keep it?", False),
    Entry("scratch", "%9", "done", 0, "codex", "done", False),
    Entry("w/main", "%1", "working", 0, "claude", "working: fix the test", True),
    Entry("w/main", "%2", "idle", 0, "teammate", "idle", True),
]


def test_every_agent_ranked_with_the_current_sessions_marked():
    assert roster.entries(fixture(), "w/main") == ENTRIES


def test_entries_survive_the_folder():
    assert roster.loaded(roster.saved(ENTRIES)) == ENTRIES


def test_the_pickers_lines_rank_the_agents_and_say_why():
    assert fields(roster.lines(ENTRIES)) == [
        ("w/fix", "%3", "agent", f"  {FILL} w/fix · claude     asks: keep it?"),
        ("scratch", "%9", "agent", f"  {FILL} scratch · codex    done"),
        ("w/main", "%1", "agent", f"{HERE} {FILL} w/main · claude    working: fix the test"),
        ("w/main", "%2", "agent", f"{HERE} {DOT} w/main · teammate  idle"),
    ]


def test_a_pickers_line_colours_its_dot_by_state_and_dims_the_label_and_why():
    first = roster.lines(ENTRIES)[0].split("\t")[3]
    assert first == (
        f"  {esc(RED, FILL)} {esc(TEXT, 'w/fix')}{esc(SUBTEXT, ' · claude')}     "
        f"{esc(SUBTEXT, 'asks: keep it?')}"
    )
    assert roster.lines(ENTRIES)[2].split("\t")[3].startswith(f"{esc(BOLD_GREEN, HERE)} ")


def test_a_long_name_is_cut_to_the_column():
    long = Entry("s" * 60, "%1", "idle", 0, "claude", "idle", False)
    (line,) = fields(roster.lines([long]))
    assert line[3] == f"  {DOT} {'s' * 47}…  idle"


def test_no_agents_is_one_line_with_nothing_to_switch_to():
    assert fields(roster.lines([])) == [("", "", "none", "no agents")]
    assert fields(roster.items([], 29)) == [("", "", "none", "no agents")]


def test_the_sidebars_items_span_two_lines_like_cards():
    assert fields(roster.items(ENTRIES, 29)) == [
        ("w/fix", "%3", "agent", "▲² w/fix · claude\n  asks: keep it?"),
        ("scratch", "%9", "agent", "✓ scratch · codex\n  done"),
        ("w/main", "%1", "agent", f"{FILL} {HERE} w/main · claude\n  working: fix the test"),
        ("w/main", "%2", "agent", f"{DOT} {HERE} w/main · teammate\n  idle"),
    ]


def test_a_sidebar_item_is_cut_to_the_width():
    (item,) = fields(roster.items(ENTRIES[2:3], 12))
    assert item[3] == f"{FILL} {HERE} w/main …\n  working: …"


def test_a_sidebar_items_mark_is_its_states_colour():
    marks = [item.split("\t")[3][: len(esc(RED, "▲²"))] for item in roster.items(ENTRIES, 29)]
    assert marks[0] == esc(RED, "▲²")
    assert roster.items(ENTRIES, 29)[2].split("\t")[3].startswith(esc(PEACH, FILL))
    assert roster.items(ENTRIES, 29)[1].split("\t")[3].startswith(esc(GREEN, "✓"))


@pytest.mark.parametrize(
    ("value", "view"),
    [("agents\n", "agents"), ("tree\n", "tree"), ("", "tree"), (None, "tree"), ("x", "tree")],
)
def test_only_agents_names_the_agent_view(value, view):
    assert roster.chosen(value) == view


def test_the_view_is_tmuxs_global_option(stubs):
    stubs.tmux.answer("show-options -gqv @switchboard-view", stdout="agents\n")
    assert roster.remembered() == "agents"


def test_a_folder_with_no_view_is_the_tree(tmp_path):
    assert roster.drawn(str(tmp_path)) == ("tree", "")
    roster.keep(str(tmp_path), "agents", "w/main")
    assert roster.drawn(str(tmp_path)) == ("agents", "w/main")


def pane_line(pane: str, endpoint: str, viewed: str) -> str:
    return f"w/main\t0\t0\t{pane}\tfzf" + "\t" * 10 + f"{endpoint}\t{viewed}\t\n"


def test_flip_switches_the_folder_sets_tmux_and_redraws_the_other_sidebars(
    stubs, tmp_path, monkeypatch
):
    monkeypatch.setenv("TMUX_PANE", "%5")
    poked = []
    monkeypatch.setattr(sidebar, "poke", lambda endpoints, shared: poked.append(list(endpoints)))
    listed = [("%1", "", "1"), ("%5", "4000 own", "1"), ("%8", "4200 away", "0")]
    listed += [("%6", "4100 key", "1"), ("%7", "starting", "1")]
    stubs.tmux.answer("set-option", stdout="".join(pane_line(*pane) for pane in listed))
    roster.keep(str(tmp_path), "tree", "w/main")
    assert roster.flip(str(tmp_path)) == "agents"
    assert roster.drawn(str(tmp_path)) == ("agents", "w/main")
    assert stubs.tmux.calls() == [
        [
            *("set-option", "-g", "@switchboard-view", "agents", ";"),
            *("list-panes", "-a", "-F", tmux.form(tmux.PANE_FIELDS)),
        ]
    ]
    assert poked == [["4100 key", "4200 away"]]
    assert roster.flip(str(tmp_path)) == "tree"
