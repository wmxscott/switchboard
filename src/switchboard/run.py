"""Running a command with a timeout, and tmux commands chained into one invocation."""

from __future__ import annotations

import os
import subprocess
from collections.abc import Sequence

TIMEOUT = 2
# The theme switchboard drew in, and the one a sidebar's fzf started in: `theme.PICKED` and
# `theme.LAUNCHED`. A tmux server that a command started would keep them for every pane.
PRIVATE = ("SWITCHBOARD_PICKED_THEME", "SWITCHBOARD_SIDEBAR_THEME")


def tmux(*commands: Sequence[str]) -> str | None:
    """Runs `commands` in one tmux invocation, chained with `;`."""
    args: list[str] = []
    for command in commands:
        args += [";", *command] if args else command
    return output("tmux", *args) if args else None


def output(*argv: str, timeout: float | None = None) -> str | None:
    """Its output, or None when it can't start, fails or is too slow."""
    env = None
    if argv[:1] == ("tmux",) and any(name in os.environ for name in PRIVATE):
        env = {name: value for name, value in os.environ.items() if name not in PRIVATE}
    try:
        result = subprocess.run(
            argv,
            env=env,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=TIMEOUT if timeout is None else timeout,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout if result.returncode == 0 else None
