# switchboard: your own order for the list

**Status:** approved by the user on 2026-12-06. The builder check is done, and its questions are answered here, each marked as my call.

## Why

The picker and the sidebar list everything in a fixed order: groups in the config's order, repos alphabetically, the default branch first and then branches alphabetically, and agents by window and pane. The user wants the list **in the order that's important and makes sense to them**, set by hand from inside switchboard. Moving something in one place moves it everywhere: the popup picker and every sidebar show the same order.

## Goals (the user's decisions)

- **Everything moves:** groups, repos, worktree rows and agents.
- **With keys, in the list itself:** in both the picker and the sidebar. Not by editing a file.
- **One order, shared:** the picker and every open sidebar show the same order, and it lasts across picker runs, sidebar restarts, tmux server restarts and reboots.
- **Saved in a file of its own** (option 1 of three): `order.json` in switchboard's state folder. The user turned down a tmux server option, which a server restart would lose, and writing into `config.toml`, which the user edits by hand.

## Non-goals

- **Moving a repo to another group.** A repo's group comes from the config. A repo moves only among the repos of its own group, or among the ungrouped repos.
- **Moving across levels.** A worktree row stays in its repo, and an agent stays in its row.
- **Sorting by a rule,** such as by urgency or by recent use.
- **A reset command.** Deleting the file resets the order. The README says so.
- **Reordering cards, the status-bar segment or the alert.** Cards stay oldest first, and the segment stays needs-you first.

## Anti-goals: what would make it a failure even if it works

- **Enter landing somewhere else because of the order.** Enter on a worktree row still lands on its most urgent agent, as in "Where Enter lands", and never on whichever agent is at the top.
- **A move that's slow to show.** In the picker, a move must not run git again: the picker never does on a fold, and it shouldn't on a move either.
- **The cursor losing the item it moved.** After a move, the cursor stays on the moved item.
- **A broken or missing file breaking the list.** An unreadable or malformed file means the default order, as a bad `config.toml` means no labels.
- **Slower hooks.** The hook never reads the order file.

## What moves, and among what

The list has the same shape as today. Each level moves only among its siblings:

| Item | Moves among | Saved by |
|---|---|---|
| A group divider | The groups | The group's name |
| A repo header under a group | That group's repos | The repo's git common dir (`Repo.path`) |
| A repo header in no group | The ungrouped repos | The repo's git common dir |
| A worktree row | Its repo's rows | The worktree's root folder |
| A row in "other" | The other rows in "other" | The session's name |
| An agent row (picker only) | Its row's agents | The agent's pane id, such as `%12` |

- **The skeleton stays:** groups first, then ungrouped repos, then "other". "other" stays last and doesn't move. The rule after the last group stays where it is.
- **The sidebar has no agent rows,** so agents can be moved only in the picker. The order you set there also applies in a repo header's preview, which lists its sessions' agents from the picker's rows. A session's own preview lists windows, not agents, and doesn't change.
- **Two sessions on one worktree** share a key. They keep today's order between them.

## Keys

- **`J`** moves the highlighted item down one place among its siblings, and **`K`** moves it up. They're Shift-j and Shift-k, beside `j` and `k`.
- **At either end** a move does nothing. It doesn't wrap around.
- **On anything that can't move,** such as the "other" header, a card, `+N more` or the gap, `J` and `K` do nothing.
- **A folded repo or group** moves like an open one, and stays folded.
- **While searching,** `J` and `K` type letters, as `j` and `k` do. They join `HELD` in both the picker and the sidebar. Out of a search, fzf still reports the last search's query, as `fold` already handles.
- **The picker's hint** names them, for example `j/k move · J/K reorder · / search · tab fold · ↵ switch · q/esc close`. The exact wording is the builder's call.

## How the order is applied

- **One function decides the order** for both the picker and the sidebar. It sorts the `Model` in `model.build` (or straight after it), so `render`, the preview and the sidebar all get it without changes of their own.
- **Placed items first.** In each sibling list, the items the file names come first, in the file's order. The rest follow in today's default order.
- **A move saves the whole sibling list** as it's shown after the move, merged with what's saved already. So after one move in a list, everything in that list is placed.
- **Saved items that aren't on screen stay in the file (my call).** Each keeps its place just after the saved item it followed before the move, or at the front if it came first. A session that's closed now comes back where it was when it reopens.
- **New items go after the placed ones,** in the default order. A new worktree, a new repo or a newly started agent shows at the end of its siblings until it's moved.
- **Items that have gone keep their place in the file,** so a worktree whose session closes and opens again comes back where it was. Agents are the exception, as below.

## The file

- **Where:** `$XDG_STATE_HOME/switchboard/order.json`, by default `~/.local/state/switchboard/order.json`. The folder is created on the first move.
- **What it holds:** the order of each sibling list, keyed by its parent. One possible shape is below. The exact shape is the builder's call, and it carries a version number so it can change later.

  ```json
  {
    "version": 1,
    "groups": ["tools", "web"],
    "repos": {"tools": ["/src/widget/.git", "/src/gadget/.git"], "": ["/src/notes/.git"]},
    "rows": {"/src/widget/.git": ["/src/widget-fix", "/src/widget"], "other": ["scratch"]},
    "agents": {"/tmp/tmux-501/default 4242": {"/src/widget-fix": ["%14", "%12"]}}
  }
  ```

- **Agents:** a pane id belongs to one tmux server, and a new server reuses ids. So agent order is saved per server, keyed by its socket path and server pid, both read from `$TMUX` with no tmux call (my call: this keeps two servers at once, such as `tmux -L work`, from wiping each other's). A move drops the slots of other servers with the same socket path, which are dead, and the ids of panes that have gone. Groups, repos and rows share one order across servers.
- **Writing:** a move reads the file, changes one sibling list and writes the file back to a temporary file that it then renames. A picker and a sidebar moving at the same moment can't leave a half-written file. The last move wins.
- **Reading:** every model build reads it once. It's small, so this costs nothing next to git.

## The picker

- **A move is instant.** The picker caches its rendered list and never runs git again on a fold. A move works the same way: it re-sorts and redraws from what the picker already has, then reloads fzf with the cursor on the moved item. How it gets the cached model back is the builder's call. One lead is to cache the `Model` itself, or the keys the order needs, next to `model.json`.
- **It tells the sidebars.** After a move, the picker runs the same refresh that `switchboard refresh` runs, so every open sidebar redraws in the new order.

## The sidebar

- **A move redraws it** in the new order, with the cursor on the moved item, and pokes every other open sidebar to do the same. It may use the redraw a poke already does, or the cached list. That's the builder's call, as long as the move feels instant.
- **The cursor follows the moved item** through the identity tracking the sidebar already has (`_key`, `steady`). A header's key is its fold's title and a row's is its session, so a moved item keeps its key.

## Telling lines apart

Each fzf line is `session<TAB>pane<TAB>group<TAB>display` today. A worktree row's pane is its most urgent agent's, which is also an agent row's pane, so those two fields can't tell a worktree row from an agent row. A move needs to know which kind of line it's on, and which group or repo a divider or header stands for. How to carry that, such as a kind field or a marker, is the builder's call. It must keep every existing use of `{1}`, `{2}` and `{3}` working, including the sidebar's `--read0` items and the preview.

## Docs and release

- **README:** a section on reordering, under the picker. It covers the keys, what moves among what, where the file lives, and that deleting it resets the order. The keys tables of the picker and the sidebar gain `J` and `K`. "Order:" in the picker's bullet list says that your order comes first.
- **The tmuxkit contract** doesn't change. No command it calls changes.
- **Version:** a minor release, 1.10.0.

## Left to the builder

- The file's exact shape, as above.
- How a line says what kind it is.
- How the picker gets back the model a move needs without running git.
- Whether the sidebar's move uses its cached list or a full redraw.
- The hint's wording.
