"""The shared model's file, and one build at a time."""

from __future__ import annotations

import fcntl
import os
import pickle
from pathlib import Path

from switchboard import __version__, snapshot
from switchboard.model import Model, Repo


def test_a_saved_model_loads_back():
    found = Model((Repo("/r", "r", "main", ()),))
    shared = snapshot.save(found)
    assert Path(shared).parent == Path(os.environ["XDG_RUNTIME_DIR"], f"switchboard-{os.getuid()}")
    assert snapshot.load(shared) == found


def test_each_tmux_server_has_its_own(monkeypatch):
    monkeypatch.setenv("TMUX", "/tmp/tmux-1/default,100,0")
    one = snapshot.save(Model())
    monkeypatch.setenv("TMUX", "/tmp/tmux-1/other,200,0")
    assert snapshot.save(Model()) != one


def test_another_versions_model_or_none_loads_nothing():
    shared = snapshot.save(Model())
    Path(shared).write_bytes(pickle.dumps(("0.0.1", Model())))
    assert snapshot.load(shared) is None
    Path(shared).write_bytes(pickle.dumps((__version__, "not a model")))
    assert snapshot.load(shared) is None
    Path(shared).write_bytes(b"garbage")
    assert snapshot.load(shared) is None
    assert snapshot.load("") is None
    assert snapshot.load(shared + ".gone") is None


def test_a_folder_others_can_write_to_is_never_used():
    shared = snapshot.save(Model())
    Path(shared).parent.chmod(0o777)
    try:
        assert snapshot.load(shared) is None
        assert snapshot.save(Model()) == ""
    finally:
        Path(shared).parent.chmod(0o700)


def test_once_runs_the_work():
    ran = []
    snapshot.once(lambda: ran.append(1))
    assert ran == [1]


def test_once_while_another_runs_leaves_it_to_run_again():
    lock = snapshot._named(".lock")
    ran = []
    with open(lock, "w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        snapshot.once(lambda: ran.append("skipped"))
        snapshot.once(lambda: ran.append("skipped"))
    assert ran == []
    snapshot.once(lambda: ran.append("again"))
    assert ran == ["again"]
    snapshot.once(lambda: ran.append("next"))
    assert ran == ["again", "next"]


def test_word_left_during_a_run_runs_it_again():
    ran = []

    def work():
        ran.append(len(ran))
        if len(ran) == 1:
            snapshot.once(lambda: ran.append("nested"))

    snapshot.once(work)
    assert ran == [0, 1]
