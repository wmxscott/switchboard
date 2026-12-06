# switchboard: the agent view

**Status:** approved by the user on 2026-12-06. The builder check is done, and its question is answered here.

## Why

The picker and the sidebar show sessions as repo → worktree → agents. That answers "where is everything", but not "what needs me next". The user wants a second view that shows **only the agents, ranked by how much they need the user**, so they can work down it, switching to each agent in turn as it needs them.

## Goals (the user's decisions)

- **Two views, in both places:** the `prefix w` picker and the sidebar each have the tree view (today's list) and the agent view.
- **`[` and `]` switch views.** They're the convention in lazygit, lazydocker and yazi for the previous and next tab. Tab already folds a repo, so it's not free.
- **Every agent, ranked.** Working and idle agents are listed too, below the ones that need you. The list is never filtered down to only the urgent ones.
- **Enter lands on the agent's pane**, as an agent row or a card does today.
- **One fzf, two lists** (approach A below): switching views reloads fzf's list; it never restarts fzf.
- **One view everywhere.** The picker and every sidebar share it: `[` or `]` in any of them switches all of them. The user works down the list from whichever sidebar they land in after each jump, so no window's sidebar may be left behind in the tree view.
- **Arriving puts the cursor on the top agent.** In the agent view, when you arrive in a window with a sidebar, its cursor goes to the top row, so Enter takes you to the next agent that needs you.

## Non-goals

- More than two views, or a key per view.
- Filtering the agent view by repo, or reordering it by hand.
- Any change to the tree view, the status-bar segment, the alert or the hooks.

## Anti-goals: what would make it a failure even if it works

- The tree view behaving any differently for someone who never presses `[` or `]`.
- `[` or `]` switching views while you're typing a search. During a search they type letters, as `j` and `k` do.
- A ranking that puts an agent that needs you below one that doesn't.
- The sidebar's cursor jumping on a redraw it didn't ask for (but see the open question on the cursor below).

## Approaches

- **A. One fzf, two lists (picked).** The view is saved in the fzf folder next to `folded.json`; `[` and `]` write it and reload, the way Tab's fold does. The sidebar's redraw, its cursor-keeping (`steady`) and the preview all keep working, with agents as one more kind of item. The cost: both views share one set of fzf options, which nothing here needs to differ.
- **B. Restart fzf on each switch**, like the sidebar's theme restart, with options per view. Rejected: a flicker and a lost search on every switch, and the picker would need a restart loop it doesn't have, to buy separate options nothing needs.
- **C. A separate key or command for agents** (`prefix a`). Rejected: the user wants to switch views in place with `[` and `]`.

## The ranking

1. **By state:** needs you, then done, then working, then idle (`panestate.URGENCY`).
2. **Within a state, the one waiting longest first.** Needs you and done go by `card_at` (when the latest prompt came, or the turn ended done), oldest first, so the top row is the one that's waited longest. Working and idle go by `at` (the last state change), oldest first.
3. **Then** a lead before a teammate, then session name, window and pane, so the order is stable.

Teammates are ranked like any agent. They never become done, as today.

## The picker's agent view

One line per agent, with the preview on the right unchanged (each line carries its session and pane):

```
[/] view · j/k move · / search · ↵ switch · q/esc close

● widget/fix-login · claude   asks: keep the old API?
● gadget/main · codex         done: refactor the parser
● widget/main · claude        working: fix flaky test
○ widget/fix-login · teammate idle
```

- **The dot** is the state's, coloured as in the tree view (`picker.ICON`, `picker.SGR`).
- **The name** is the session's name, then `·` and the agent's label (`picker.label`). An agent in the session you're in gets the tree view's green `◉` mark.
- **The why** is the cards' second line (`cards._why`), extended for the two states cards never show: `working: <task>` (else `working`), and `idle`. Dim, after the names, which are padded to one column.
- **Tab does nothing** in the agent view: its lines are in no group, which `picker.fold` already treats as nothing to fold.
- **The hints** gain `[/] view` in both views. Searching hides it, as it hides the rest.
- **The cursor** starts on the top row in the agent view, and on the current session's row in the tree view, as now.
- **No agents:** a single muted `no agents` line, with no session, so Enter does nothing on it.

## The sidebar's agent view

Two lines per agent, in the cards' style, since the sidebar is 32 columns wide:

```
▲ widget/fix-login · claude
  asks: keep the old API?
✓ gadget/main · codex
  done: refactor the parser
● widget/main · claude
  working: fix flaky test
○ widget/fix-login · teammate
  idle
```

- **Marks:** ▲ and ✓ as the cards (`attention.MARK`, with the superscript count for several prompts), and the tree view's dots for working and idle.
- **No cards, no gap.** The agent view is the cards' job done for every agent, so it has no stack under it. The list starts at the top of the pane, like the tree view.
- **Agents in the sidebar's own session are listed,** with the `◉` mark, since the view shows every agent. (Cards leave them out because of the slow-approved-command case; here they rank by state like any other.)
- **Keys:** as in the tree view: `j`/`k`, `g`/`G` (top and last item), `/`, Enter or a double click to switch. Tab does nothing. `[` and `]` switch views.
- **Redraws** keep working as now: every poke reloads the current view.
- **Switching views** puts the cursor on the top row of the agent view, or on the current session's row of the tree view, as when the sidebar opens. That goes for every open sidebar, since they all switch together.

### The sidebar's cursor in the agent view

Enter switches the client to the agent's session, away from the sidebar it was pressed in. The next jump is made from the sidebar in the window you land in, if it has one.

- **Arriving:** when a client comes to view a sidebar's window (it wasn't viewing it at the sidebar's last draw, and now is), the sidebar's cursor goes to the top row. This covers the window Enter lands in, and coming back to a window you left.
- **Otherwise, it stays on its agent,** today's rule, keyed by the agent's pane: another agent changing state re-ranks the list, and the cursor must not jump for that. If its agent goes, the nearest agent that's left takes its place, as `steady` does for cards.
- **The tree view** keeps today's rule everywhere.
- **What triggers the redraw on arrival:** a switch of session already pokes every sidebar (`client-session-changed` runs `switchboard seen`, which refreshes). A switch of window within one session pokes nothing today, so landing on an agent in another window of the same session doesn't move the cursor unless the builder adds a hook for it (`session-window-changed` or `client-session-changed`'s window equivalent) to the tmux setup. Worth adding if it's one line in the README's setup.

## The shared view

- One global tmux option, `@switchboard-view` (`tree` or `agents`), holds the view. Unset, or any other value, means `tree`.
- **`[` or `]`** in the picker or any sidebar sets it, then pokes every open sidebar, as `switchboard refresh` does, so they all redraw in it. The one where the key was pressed reloads straight away, as a fold does.
- **The picker** opens in it. **A sidebar** draws in it at every redraw, including a theme restart and one tmux-resurrect brings back.

## What changes where

- `picker.py`: render the agent view's lines; the view file in the folder; `[`/`]` bindings and the hint; `[` and `]` added to `HELD`; the starting cursor.
- `sidebar.py`: the agent view's items with no cards; `[`/`]` in its keys and `HELD`; `_key` and `steady` learn an agent item, keyed by its pane; the arrival rule, which needs the clients viewing the sidebar's window recorded at each draw.
- `cards.py`: `_why` covers working and idle, or a shared helper does.
- A small ranking function next to `tmux.most_urgent`.
- `README.md`: the views, the keys tables, the sketches. A minor version bump, as each feature has had.
- Tests for the ranking, both renders, the view switch and the sidebar's cursor keys.

## Left to the builder

- Column widths and padding in the picker's agent view, and how the why is cut.
- Whether the agent view's lines are built in `picker.py` or a new module.
- How `[`/`]` set the global option and reload (a hidden subcommand, like `__fold`).
- How a sidebar tells that a client has arrived: for example, the clients viewing its window (`list-clients` with `#{window_id}`) recorded in its folder at each draw.
