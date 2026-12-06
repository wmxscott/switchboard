"""Running commands, and keeping switchboard's own variables from tmux."""

from __future__ import annotations

import os
import shlex
import subprocess
from pathlib import Path

from switchboard import picker, run, sidebar, theme

ENV_SPY = "#!/bin/sh\nenv | grep '^SWITCHBOARD_' | sort | tee -a {log}\n"


def spy(tmp_path: Path, name: str) -> Path:
    """`name`, as a command that prints switchboard's variables, and keeps them in the file it
    gives."""
    log = tmp_path / f"{name}-env"
    path = tmp_path / "bin" / name
    path.write_text(ENV_SPY.format(log=shlex.quote(str(log))))
    path.chmod(0o755)
    return log


def test_the_private_names_are_the_theme_s(stubs):
    assert run.PRIVATE == (theme.PICKED, theme.LAUNCHED)
    assert sidebar.LAUNCHED == theme.LAUNCHED


def test_tmux_never_gets_switchboard_s_own_theme(stubs, monkeypatch, tmp_path):
    """A tmux server started by any of switchboard's commands would hand it to every pane and
    popup after. The user's own `SWITCHBOARD_THEME` goes through, as anything else of theirs."""
    spy(tmp_path, "tmux")
    monkeypatch.setenv("SWITCHBOARD_THEME", "auto")
    monkeypatch.setenv(theme.PICKED, "dark")
    monkeypatch.setenv(theme.LAUNCHED, "dark")
    assert run.tmux(("new-session", "-d")) == "SWITCHBOARD_THEME=auto\n"
    assert theme.PICKED in os.environ


def test_other_commands_keep_it(stubs, monkeypatch, tmp_path):
    """fzf's commands, the preview among them, read the picked theme."""
    spy(tmp_path, "other")
    monkeypatch.setenv(theme.PICKED, "dark")
    assert run.output("other") == f"{theme.PICKED}=dark\n"


def test_the_sidebar_s_switch_from_fzf_keeps_it_from_tmux(stubs, monkeypatch, tmp_path):
    """What the sidebar's fzf runs inherits the theme it started in."""
    log = spy(tmp_path, "tmux")
    switch = shlex.join([*picker.command(), "__switch", "w/main", "%1"])
    env = {**os.environ, theme.PICKED: "dark", theme.LAUNCHED: "dark", sidebar.FOLDER: "/f"}
    result = subprocess.run(["sh", "-c", switch], capture_output=True, timeout=30, env=env)
    assert result.returncode == 0, result.stderr
    assert log.read_text() == f"{sidebar.FOLDER}=/f\n"
