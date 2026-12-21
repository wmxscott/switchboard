"""The switcher's model: tmux sessions grouped by repo, each with its agents and their state."""

from __future__ import annotations

import os
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from switchboard import git, panestate, projects, tmux
from switchboard.git import Status, Worktree
from switchboard.projects import Group, Label, Project
from switchboard.tmux import Pane, Session


@dataclass(frozen=True)
class Row:
    session: Session
    worktree: Worktree | None
    agents: tuple[Pane, ...] = ()
    status: Status | None = None

    @property
    def state(self) -> str | None:
        return panestate.most_urgent(agent.state for agent in self.agents)

    @property
    def target(self) -> Pane | None:
        return tmux.most_urgent(self.agents)


@dataclass(frozen=True)
class Repo:
    path: str
    name: str
    default_branch: str
    rows: tuple[Row, ...]
    label: Label | None = None

    @property
    def title(self) -> str:
        return self.label.title if self.label else self.name

    @property
    def group(self) -> Group | None:
        return self.label.group if self.label else None

    @property
    def counts(self) -> Counter[str]:
        return Counter(row.state for row in self.rows if row.state)


@dataclass(frozen=True)
class Model:
    repos: tuple[Repo, ...] = ()
    other: tuple[Row, ...] = ()


def load(git_status: bool = True) -> Model:
    """Every session, in the user's own order."""
    sessions = tmux.sessions()
    if not sessions:
        return Model()
    return ordered(build(sessions, tmux.panes(), projects.load(), git_status))


def ordered(found: Model) -> Model:
    """`found` in the user's own order."""
    from switchboard import order, state

    return order.apply(found, state.load(), order.server())


def build(
    sessions: Sequence[Session],
    panes: Iterable[Pane],
    project_list: Sequence[Project] = (),
    git_status: bool = True,
) -> Model:
    """Without `git_status`, no row has one."""
    panes = list(panes)
    agents = tmux.agents_by_session(panes)
    where = {session.name: _where(session) for session in sessions}
    trees = git.each(git.worktree, filter(None, where.values()))
    lost = {name for name, path in where.items() if not trees.get(path)}
    if lost:
        folders = _folders(panes, lost)
        found = (path for paths in folders.values() for path in paths if path not in trees)
        trees |= git.each(git.worktree, found)
        for name, paths in folders.items():
            where[name] = next((path for path in paths if trees[path]), where[name])
    roots = (tree.root for tree in trees.values() if tree)
    statuses = git.statuses(roots) if git_status else {}
    grouped: dict[str, list[Row]] = defaultdict(list)
    other = []
    for session in sessions:
        tree = trees.get(where[session.name])
        status = statuses.get(tree.root) if tree else None
        row = Row(session, tree, agents.get(session.name, ()), status)
        (grouped[tree.repo] if tree else other).append(row)
    defaults = git.each(git.default_branch, grouped)
    labels = projects.labels(project_list, grouped) if project_list and grouped else {}
    repos = []
    for path, rows in grouped.items():
        branch = defaults[path]
        repos.append(
            Repo(path, git.repo_name(path), branch, _ordered(rows, branch), labels.get(path))
        )
    repos.sort(key=_rank)
    other.sort(key=lambda row: row.session.name.casefold())
    return Model(tuple(repos), tuple(other))


def _rank(repo: Repo) -> tuple:
    """Grouped repos first, by their group's rank, then the rest, each by title."""
    group = repo.group
    place = (0, group.rank, group.name.casefold()) if group else (1, 0, "")
    return (*place, repo.title.casefold(), repo.path)


def _where(session: Session) -> str:
    path = session.tag or session.path
    return os.path.realpath(path) if os.path.isabs(path) else ""


def _folders(panes: Iterable[Pane], sessions: set[str]) -> dict[str, list[str]]:
    """The folders of each of `sessions`' panes but its sidebars, by window and pane. tmux-resurrect
    restores a session in its first pane's folder, which is a sidebar's, `~`, where it's pinned."""
    found: dict[str, list[str]] = defaultdict(list)
    for pane in sorted(panes, key=lambda pane: (pane.window, pane.index)):
        if pane.session in sessions and not pane.sidebar and os.path.isabs(pane.path):
            found[pane.session].append(os.path.realpath(pane.path))
    return found


def _ordered(rows: list[Row], default: str) -> tuple[Row, ...]:
    def key(row: Row) -> tuple[bool, str, str]:
        branch = row.worktree.branch if row.worktree else ""
        return (branch != default, branch.casefold(), row.session.name)

    return tuple(sorted(rows, key=key))
