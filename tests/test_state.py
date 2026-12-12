from __future__ import annotations

import json
import threading

from switchboard import state


def test_the_file_round_trips_under_xdg_state_home(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    state.save({"groups": ["web"]})
    where = tmp_path / "state" / "switchboard" / "state.json"
    assert json.loads(where.read_text()) == {"groups": ["web"], "version": 1}
    assert state.load() == {"groups": ["web"], "version": 1}


def test_a_missing_or_broken_file_is_no_state(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    assert state.load() == {}
    (tmp_path / "switchboard").mkdir()
    (tmp_path / "switchboard" / "state.json").write_text("{nope")
    assert state.load() == {}
    (tmp_path / "switchboard" / "state.json").write_text('["a list"]')
    assert state.load() == {}


def test_the_earlier_order_file_is_read_until_the_state_is_saved(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    (tmp_path / "switchboard").mkdir()
    (tmp_path / "switchboard" / "order.json").write_text('{"version": 1, "groups": ["web"]}')
    assert state.load() == {"version": 1, "groups": ["web"]}
    state.update(lambda saved: {**saved, "folded": [["other"]]})
    assert state.load() == {"version": 1, "groups": ["web"], "folded": [["other"]]}
    (tmp_path / "switchboard" / "state.json").write_text("{nope")
    assert state.load() == {}


def test_an_update_that_makes_none_saves_nothing(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    assert state.update(lambda saved: None) is None
    assert not (tmp_path / "switchboard" / "state.json").exists()


def test_updates_at_the_same_moment_keep_each_other_s_change(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))

    def add(n: int) -> None:
        state.update(lambda saved: {**saved, "seen": [*saved.get("seen", []), n]})

    threads = [threading.Thread(target=add, args=(n,)) for n in range(20)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(state.load()["seen"]) == list(range(20))
