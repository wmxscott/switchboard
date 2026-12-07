"""The user's own order: applying it to the model, moving an item, and the file it lives in."""

from __future__ import annotations

import json

import pytest

from switchboard import order
from switchboard.git import Worktree
from switchboard.model import Model, Repo, Row
from switchboard.projects import Group, Label
from switchboard.tmux import Pane, Session

SERVER = "/tmp/tmux-501/default 100"
TOOLS, WEB = Group("tools", "", 0), Group("web", "", 1)


def row(name: str, root: str = "", *agents: str) -> Row:
    tree = Worktree(root, name, "") if root else None
    panes = tuple(Pane(name, n, pane, "claude", "lead", "idle") for n, pane in enumerate(agents))
    return Row(Session(name, "", root or "/tmp"), tree, panes)


def repo(path: str, group: Group | None = None, *rows: Row) -> Repo:
    label = Label("", path.strip("/"), group) if group else None
    return Repo(path, path.strip("/"), "main", rows, label)


def fixture() -> Model:
    return Model(
        (
            repo("/a", TOOLS, row("a/main", "/a/main", "%1", "%2"), row("a/x", "/a/x")),
            repo("/b", TOOLS),
            repo("/c", WEB),
            repo("/d"),
            repo("/e"),
        ),
        (row("home"), row("notes")),
    )


def groups(found: Model) -> list[str]:
    seen = [r.group.name for r in found.repos if r.group]
    return list(dict.fromkeys(seen))


def paths(found: Model) -> list[str]:
    return [r.path for r in found.repos]


def test_nothing_saved_keeps_the_default_order():
    assert order.apply(fixture(), {}, SERVER) == fixture()


def test_saved_groups_come_first_in_their_saved_order():
    found = order.apply(fixture(), {"groups": ["web"]}, SERVER)
    assert groups(found) == ["web", "tools"]
    assert paths(found) == ["/c", "/a", "/b", "/d", "/e"]


def test_saved_repos_reorder_within_their_group_and_new_ones_follow():
    saved = {"repos": {"tools": ["/b"], "": ["/e", "/d"]}}
    assert paths(order.apply(fixture(), saved, SERVER)) == ["/b", "/a", "/c", "/e", "/d"]


def test_saved_rows_reorder_within_their_repo_and_in_other():
    saved = {"rows": {"/a": ["/a/x", "/a/main"], "other": ["notes"]}}
    found = order.apply(fixture(), saved, SERVER)
    assert [r.session.name for r in found.repos[0].rows] == ["a/x", "a/main"]
    assert [r.session.name for r in found.other] == ["notes", "home"]


def test_saved_agents_reorder_only_on_their_own_server():
    saved = {"agents": {SERVER: {"/a/main": ["%2", "%1"]}}}
    found = order.apply(fixture(), saved, SERVER)
    assert [a.id for a in found.repos[0].rows[0].agents] == ["%2", "%1"]
    other = order.apply(fixture(), saved, "/tmp/tmux-501/default 200")
    assert [a.id for a in other.repos[0].rows[0].agents] == ["%1", "%2"]


@pytest.mark.parametrize(
    ("item", "step", "key", "expected"),
    [
        (("group", "tools"), 1, "groups", ["web", "tools"]),
        (("repo", "tools", "/b"), -1, "repos", {"tools": ["/b", "/a"]}),
        (("repo", "", "/d"), 1, "repos", {"": ["/e", "/d"]}),
        (("row", "/a", "/a/main"), 1, "rows", {"/a": ["/a/x", "/a/main"]}),
        (("row", "other", "notes"), -1, "rows", {"other": ["notes", "home"]}),
        (("agent", "/a/main", "%1"), 1, "agents", {SERVER: {"/a/main": ["%2", "%1"]}}),
    ],
)
def test_a_move_saves_the_whole_sibling_list(item, step, key, expected):
    saved = order.move({}, fixture(), item, step, SERVER)
    assert saved == {"version": 1, key: expected}


@pytest.mark.parametrize(
    ("item", "step"),
    [
        (("group", "tools"), -1),
        (("group", "web"), 1),
        (("repo", "tools", "/a"), -1),
        (("repo", "web", "/c"), 1),
        (("row", "/a", "/a/x"), 1),
        (("agent", "/a/main", "%2"), 1),
        (("repo", "tools", "/gone"), 1),
        (("other",), 1),
    ],
)
def test_a_move_past_either_end_or_of_something_unknown_changes_nothing(item, step):
    assert order.move({}, fixture(), item, step, SERVER) is None


def test_a_move_keeps_saved_items_that_arent_shown_after_the_one_they_followed():
    saved = {"repos": {"": ["/gone-first", "/d", "/gone", "/e"]}}
    found = order.apply(fixture(), saved, SERVER)
    moved = order.move(saved, found, ("repo", "", "/e"), -1, SERVER)
    assert moved["repos"][""] == ["/gone-first", "/e", "/d", "/gone"]


def test_a_move_of_an_agent_drops_dead_servers_on_its_socket_and_dead_panes():
    saved = {
        "agents": {
            "/tmp/tmux-501/default 50": {"/a/main": ["%2", "%1"]},
            "/tmp/tmux-501/work 60": {"/w": ["%7"]},
            SERVER: {"/a/main": ["%1", "%2"], "/a/x": ["%9"]},
        }
    }
    moved = order.move(saved, fixture(), ("agent", "/a/main", "%1"), 1, SERVER)
    assert moved["agents"] == {
        "/tmp/tmux-501/work 60": {"/w": ["%7"]},
        SERVER: {"/a/main": ["%2", "%1"]},
    }


def test_the_server_comes_from_tmux_s_socket_and_pid(monkeypatch):
    monkeypatch.setenv("TMUX", "/tmp/tmux-501/default,4242,0")
    assert order.server() == "/tmp/tmux-501/default 4242"
    monkeypatch.delenv("TMUX")
    assert order.server() == ""


def test_the_file_round_trips_under_xdg_state_home(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    order.save({"version": 1, "groups": ["web"]})
    where = tmp_path / "state" / "switchboard" / "order.json"
    assert json.loads(where.read_text()) == {"version": 1, "groups": ["web"]}
    assert order.load() == {"version": 1, "groups": ["web"]}


def test_a_missing_or_broken_file_is_no_order(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    assert order.load() == {}
    (tmp_path / "switchboard").mkdir()
    (tmp_path / "switchboard" / "order.json").write_text("{nope")
    assert order.load() == {}
    (tmp_path / "switchboard" / "order.json").write_text('["a list"]')
    assert order.load() == {}


def test_a_malformed_entry_is_ignored():
    saved = {"groups": "web", "repos": {"": "x"}, "rows": [], "agents": {SERVER: 3}}
    assert order.apply(fixture(), saved, SERVER) == fixture()
