# The agent view: plan

From [the design](../specs/2026-12-06-agent-view-design.md). One pull request, built test-first.

1. **Ranking.** `tmux.ranked(agents)`: by `URGENCY`, then `card_at` for needs you and done, `at` for working and idle, oldest first, then lead before teammate, session, window, pane.
2. **The why line for every state.** `cards.why(agent)`: the cards' text for needs you and done, `working: <task>` or `working`, and `idle`.
3. **`roster.py`.** The shared view (`@switchboard-view`, `tree` or `agents`, read and written in tmux), and the agent view's entries: each agent's session, pane, state, prompt count, label, why, and whether it's in the current session. Renders the picker's one-line rows and the sidebar's two-line items. Agent items carry the group `agent`, so Tab folds nothing.
4. **Picker.** Renders both views into its folder; `rows` and the first list follow the folder's view; `[` and `]` run `__view`, which flips the view, writes it to the folder and tmux, pokes the open sidebars, and reloads with the cursor on the top row or the current session's row. `[` and `]` are held during a search. The hint gains `[/] view`.
5. **Sidebar.** `_draw` reads the shared view and the clients viewing its window; the agent view has no cards. `_key` and `steady` learn agent items. A change of view, or a client arriving in the agent view, sends the cursor to the top row (agents) or the current session's row (tree). `[` and `]` run `__view`.
6. **tmux setup.** `session-window-changed` refreshes, so landing in another window of the same session moves the cursor too.
7. **README, version 1.9.0.**
