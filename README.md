# switchboard

[![CI](https://github.com/wmxscott/switchboard/actions/workflows/ci.yml/badge.svg)](https://github.com/wmxscott/switchboard/actions/workflows/ci.yml)

A keyboard-only tmux session switcher for people who run coding agents in tmux: Claude Code, Codex and Pi. It groups your sessions by git repository, and shows which agents are working, which are done, and which need you.

There are five pieces:

- **The picker.** One key opens it in a popup. It lists every session as repo → worktree → agents, with each agent's state, and previews the highlighted session. `]` switches to [the agent view](#the-agent-view): every agent, the ones that need you first. `j`/`k` and Enter switch, and `q` closes. No mouse.
- **The sidebar.** Another key opens the picker's list, compact, in a narrow pane on the left of the window. It stays open and redraws itself as states change. Under the list, a card for each agent elsewhere that needs you or is done says why, and Enter on it lands on that agent's pane.
- **The status-bar segment.** It names the other sessions whose agents need you or are done. It hides in a window with a sidebar, whose cards stand in for it.
- **The alert.** A tmux message on every client whose window has no sidebar, and a short sound, when an agent in a session no one is looking at needs you or finishes.
- **The hook.** Each agent runs `switchboard hook [--agent NAME] <event>` on its events, and that keeps its state up to date. Claude Code and Codex run it from their hooks, and Pi from an extension. Other agents can be [added](#adding-an-agent).

State lives in tmux pane options on each agent's pane. There's no daemon and no polling, and the only files are a cache and [your own order](#your-own-order). One of them, `@switchboard-session-id`, holds the agent's own session id, so another tool can find the session of a pane's agent, such as hotbar's `env` with `#{@switchboard-session-id}`.

## The picker

```
[/] view · j/k move · J/K reorder · / search · tab fold · ↵ switch · q/esc close

▸ gadget  1 done
▾ widget  1 needs you · 1 working
│ ◉ main       ~2     ●
│   └ ● claude · win 1 · working
│   fix-login  ~1 ↑3  ●
│   ├ ● claude · win 0 · needs you
│   └ ○ teammate · win 2 · idle
▾ other
│   notes
```

The picker draws its icons from a [Nerd Font](https://www.nerdfonts.com): the sketch above stands in plain characters for them, and leaves out the dots' [colours](#states).

- **Repo headers** show the repo's name, or its [label](#project-labels), and how many of its sessions need you, are done or are working. A caret pointing down is open, and one pointing right is folded.
- **Group dividers** head the repos of each [group](#project-labels) in your config, such as `▾ 🔧 tools  1 done ───`, with the group's counts. The group's repos sit indented under it, and Tab on the divider folds them all. Without any groups in the config, there are no dividers.
- **Worktree rows** show the branch (in "other", the session's name), its git status and the most urgent agent's state. `~2` is two uncommitted changes, and `↑3` is three commits not pushed. The session you're in wears a grey band across its row, and the cursor starts there. The cursor wears the same grey, marked by fzf's pointer.
- **Agent rows** sit under their worktree, in a softer colour, each starting with its state's dot. Each names the agent by its label, `claude`, `codex` or `pi`, or `teammate` for an agent-team teammate in its own pane, then the window it's in. Enter on one lands on its pane.
- **Order:** [your own](#your-own-order), where you've set one. Otherwise, groups in the config's order, each with its repos alphabetically, then repos in no group alphabetically, then "other" for sessions outside any repo. Within a repo, the default branch comes first, then the rest alphabetically, and within a worktree, agents by window and pane.
- **The preview** on the right shows the session's group, if it has one, its folder, its windows with an agent's icon on the window that holds it, and the last lines of the pane Enter [lands on](#where-enter-lands), or of its active pane when it has no agents. So you can see what an agent is asking before you switch. On a repo header, it shows the repo's sessions and their agents, and on a group divider, its repos and theirs.

Git status is read for every worktree at once, with a one-second limit. A slow or broken repo shows no status rather than holding up the list.

The picker's colours are Catppuccin Latte in light mode and Macchiato in dark mode, as in [wkt](https://github.com/wmxscott/wkt)'s picker. It chooses once when it starts: [`SWITCHBOARD_THEME`](#configuration) if it's `light` or `dark`, else theme-monitor's trigger file, else, inside tmux, the light or dark mode your terminal reports to tmux, else macOS's own setting, else light. The cursor's band is switchboard's too, the same grey as the current session's, so the two never leave a gap between them. fzf's other colours, such as its pointer's, come from your fzf settings, as wkt's do.

[The sidebar](#the-sidebar) chooses again at every redraw, so it follows a change of mode. When the theme it finds isn't the one its fzf started in, it starts fzf again in place, in the same pane, keeping its folded repos and the row or card the cursor was on, so that fzf's own colours, and any your fzf settings pick by mode, follow too. A search in progress is cleared. With the theme hooks in [tmux setup](#tmux-setup), a change of mode redraws it at once.

### Keys

| Key | Does |
|---|---|
| `j` / `k` | Move. A count typed first, as in vim, moves that many rows: `3j` moves down three |
| Ctrl-D / Ctrl-U | Jump down or up to the next worktree or agent that isn't idle. A count jumps that many: `2` Ctrl-D lands on the second |
| `g` or `gg` / `G` | Jump to the top or the bottom |
| `[` / `]` | Switch between the tree and [the agent view](#the-agent-view) |
| `/` | Search. After that, `j`, `k`, `J`, `K`, `g`, `G`, `q`, `[`, `]` and digits type, the arrow keys move, and Ctrl-D and Ctrl-U edit the search as usual |
| Tab | Fold or unfold the highlighted row's repo, or on a group divider, the whole group. The picker and every sidebar share their folds, which last until you unfold them, through restarts too. In the agent view, nothing |
| `J` / `K`, or Alt-j / Alt-k | Move the highlighted group, repo, worktree or agent down or up. See [your own order](#your-own-order). In the agent view, nothing |
| Enter | Switch to the highlighted session, onto the pane of [one of its agents](#where-enter-lands). On an agent row, onto that agent's pane. On a repo header, nothing |
| `q` / Esc | Close. While searching, Esc clears the search and goes back to `j` and `k` |

The header shows the keys that work at the moment, and changes when you search.

### The agent view

```
[/] view · j/k move · J/K reorder · / search · tab fold · ↵ switch · q/esc close

  ● widget/fix-login · claude    asks: keep the old API?
  ● gadget/main · codex          done: refactor the parser
◉ ● widget/main · claude         working: fix flaky test
  ○ widget/fix-login · teammate  idle
```

`[` or `]` switches the list to every agent, one line each, ranked by how much it needs you. Pressed again, it switches back to the tree.

- **The order:** needs you, then done, then working, then idle. Within each, the one that's waited longest comes first: a needs-you agent by its latest prompt, a done one by when its turn ended, and the rest by their last change of state. On a tie, a lead comes before a teammate, then by session, window and pane.
- **Each line** has the agent's state dot, its session and label, and why: the [card's](#cards) second line for needs you and done, `working: <task>` while it works, else `idle`. The green `◉` marks the agents in the session you're in.
- **The cursor** starts on the top row, so Enter lands on the agent that's waited longest for you.
- **The preview** shows the agent's pane, as on an agent row.
- **With no agents,** it shows `no agents`, and Enter does nothing.
- **One view everywhere.** The picker and every [sidebar](#the-sidebar) share it: switching in one switches the open sidebars too, and the next picker or sidebar opens in it. It's kept in the global tmux option `@switchboard-view`.

### Your own order

`J` moves the highlighted item down one place, and `K` moves it up. They work in the picker and in [the sidebar](#the-sidebar), and both show the same order, which lasts across restarts and reboots.

| On | Moves it among |
|---|---|
| A group divider | The groups |
| A repo header | The repos of its group, or the repos in no group |
| A worktree row | Its repo's worktrees, or the sessions in "other" |
| An agent row (picker only) | Its worktree's agents |

- **The shape stays:** groups first, then repos in no group, then "other", which doesn't move. A repo stays in the group the config gives it.
- **At either end,** and on anything that can't move, such as the "other" header or a card, `J` and `K` do nothing. They do nothing in [the agent view](#the-agent-view) either, which keeps its own ranking. While searching, they type letters.
- **New things,** such as a new worktree or a newly started agent, go after the ones you've placed, in the default order.
- **A session that closes** keeps its place, and comes back there when it opens again.
- **Every open sidebar** redraws in the new order as soon as you move something.
- **Enter still lands** on the most urgent agent, whichever is at the top. See [where Enter lands](#where-enter-lands).

The order is kept in `~/.local/state/switchboard/state.json`, which follows `$XDG_STATE_HOME`, with your folds. Delete it to go back to the default order with nothing folded. switchboard 1.18 and earlier kept the order in `order.json` beside it, which is read until the first move or fold saves `state.json`. Agents are saved by their tmux pane, which only lasts as long as the tmux server, so a new server starts them in the default order again.

### Where Enter lands

Picking a session lands on one of its agents' panes, every time, even when nothing needs you. tmux switches to the session and selects that agent's window and pane. With several agents, teammates included, it picks:

1. **The most urgent:** needs you, then done, then working, then idle.
2. **On a tie,** the lead before a teammate.
3. **Then** the lowest window, then the lowest pane in it.

- **An agent row**, or a sidebar's [card](#cards), lands on that agent's pane.
- **A session with no agents** switches to it as before, onto the window it was on.
- **A pane that has closed** since the list was drawn, as when its agent exits, switches to its session instead.
- **The sidebar** lands the same way.

## The sidebar

```
▸ gadget ●
▾ widget
│ ◉ main       ●
│   fix-login  ●
▾ other
│   notes
```

`prefix b` opens it in a 32-column pane down the left edge of the current window, full height, whichever pane you're in. It takes the focus, so you can move through it straight away. Pressed again, it closes it, the other panes get back the widths it took, and the focus goes back to the pane you came from.

- **It shows** the picker's list, compact: repo headers, and worktree rows with their state dot. Agents fold into the dot. There are no counts, no git status and no preview, and long names are cut short with `…`. Any [cards](#cards) go under the list.
- **A folded repo** shows the dot of its most urgent state after its name, so a fold never hides a session that needs you. An open repo's header has no dot.
- **Groups** get the picker's dividers, drawn across the pane, and a folded group's divider ends in its most urgent dot. Their repos aren't indented here, to leave the columns for names, so a plain rule ends the last group instead.
- **The keys** are the picker's: `j`/`k`, with a count, Ctrl-D/Ctrl-U to jump to the next row or card whose agent isn't idle, `[`/`]` to switch views, `/` to search, Tab to fold, `J`/`K` or Alt-j/Alt-k to [move](#your-own-order) a group, repo or worktree, and Enter or a double click to switch. `G` jumps to the newest card, or to the last row when there are none, and `g`, or `gg` as in vim, to the top. While searching, `g`, `G`, `J`, `K`, `[`, `]` and digits type, as `j` and `k` do. Nothing in the sidebar closes it: `q` does nothing, and Esc only leaves a search. Close it with `prefix b` again, or Ctrl-C.
- **Enter switches** the client viewing the sidebar to the highlighted session, onto its agent's pane as in [the picker](#where-enter-lands). The sidebar stays in its window: it doesn't follow you to the other session, or to another window of its own.
- **It redraws live.** Every state change, every switch of session, and every `switchboard refresh` asks each open sidebar to reload. So does each session created or closed, and each change between light and dark mode, with the hooks in [tmux setup](#tmux-setup). There's no polling. A redraw never moves the cursor off its row or card, except as [the agent view](#in-the-sidebar) says.
- **The sidebars on screen go first.** Those in a window a client is viewing redraw at once, and the rest a moment later, so that they don't hold up the ones you see.
- **The list is built once.** A change builds the list of sessions and agents once, in the background, without git status, which the sidebar doesn't show, and every sidebar draws from it. A move or a switch of view redraws from the last one. It's cached in `switchboard-<uid>` under `$XDG_RUNTIME_DIR`, else your temporary folder, a file per tmux server, which a later change overwrites.
- **Layouts leave it alone.** After `select-layout`, as `prefix M-1` to `M-7` and `prefix E` run, the other panes take the layout and the sidebar stays down the left edge, 32 columns wide, and first in the window's pane numbers. tmux has no hook after `next-layout`, so [tmux setup](#tmux-setup) binds `prefix Space` to `select-layout -n`, which picks the same next layout.
- **The cursor goes home when you leave.** Once the focus leaves the sidebar's pane, the cursor moves back to the session you're in, so only that session's band shows. Coming back, you start from there. It needs `focus-events` on, as in [tmux setup](#tmux-setup). The agent view and a search keep theirs.

Each sidebar's fzf listens on a local port, which it records with a random key in its pane's `@switchboard-sidebar` option. That option is also how `prefix b` finds the window's sidebar. A pane it has just opened holds `starting` until fzf records its port, and keeps the window's layout from before it in `@switchboard-layout`. If you split or close a pane while the sidebar is open, that layout no longer fits, and closing the sidebar leaves the widths as they are.

### Cards

```
▸ gadget ●
▾ widget
│ ◉ main       ●
│   fix-login  ●
▾ other
│   notes


─────────────────────────────
✓ gadget/main · codex
  done: refactor the parser
▲ widget/fix-login · claude
  asks: keep the old API?
```

An agent in another session that needs you or is done gets a card at the bottom of the sidebar. It says which agent, and why it needs you or what it finished.

- **Which agents:** each one that needs you (▲) or is done (✓). Working and idle agents get none, and neither does any agent in the sidebar's own session, as the status bar never names your own session. A teammate gets a card only when it needs you, since teammates never become done.
- **The first line** is the mark, the agent's session, and its label: `claude`, `codex`, `pi` or `teammate`. When one agent has several prompts waiting, the mark counts them, as in `▲²`.
- **The second line** says why, as in the table below. With several prompts waiting, it's the newest one's reason.
- **Both lines** are cut to the sidebar's width with `…`.
- **The order** is oldest at the top and newest at the bottom. A needs-you card dates from its agent's latest prompt, and a done card from when its turn ended.
- **When a card goes:** it follows its agent's state, and there's no dismissing it. A needs-you card goes once you answer and the agent carries on, and a done card once you visit its session. With Claude Code, two cases keep a needs-you card, as they keep ▲:
  - a slow command you've approved keeps it until the command ends (see [why](#a-slow-approved-command));
  - a prompt you've rejected or interrupted keeps it until your next typed prompt, or until Claude Code's idle notification, which it sends after about a minute at its prompt with no dialog open.

The second line, by agent and event:

| Agent | Event | Second line |
|---|---|---|
| Claude Code | `PermissionRequest` for Bash | `run: <command>` |
| Claude Code | `PermissionRequest` for a tool with a `file_path`, such as Edit | `<verb>: <path>`, as in `edit: src/app.py`. The verb is `edit`, `write` or `read`, else the tool's name in lower case. The path is relative to the agent's folder when it's inside it |
| Claude Code | `PermissionRequest` for any other tool | The tool's name, such as `WebFetch` |
| Claude Code | `PreToolUse` for `AskUserQuestion` | `asks: <first question>` |
| Claude Code | `PreToolUse` for `ExitPlanMode` | `plan ready for review` |
| Claude Code | `Notification` of a permission prompt or an MCP server asking for input, when nothing else is waiting | Its message |
| Codex | `PermissionRequest` | As Claude Code's |
| Codex | `PreToolUse` for `request_user_input` | `asks: <first question>` |
| Pi | `ui_prompt_start` | The dialog's title, else its kind |
| Pi | `plannotator_opened` | `plan ready for review` |
| Any | A turn ends done | `done: <task>`, else `done` |
| Any | Needs you, with no reason given | `needs you` |

- **The task** is the first line of the prompt you last typed, from Claude Code's and Codex's `UserPromptSubmit`, and Pi's `input`.
- **Pi's** dialog title and task come from the [ai-toolkit](https://github.com/wmxscott/ai-toolkit) extension, which sends `title` with `ui_prompt_start` and forwards `input`. With an older extension, a dialog's card shows only its kind, and a done card says `done`.
- **Each reason and task** is kept as one line of at most 200 characters, and cut to fit only when it's drawn.
- **A reason can hold a secret.** A card can show a command line as the agent sent it, tokens and passwords included. It's kept in a pane option, which only your own tmux server can read, and shown only on your own screen, where the agent's prompt already shows it.

The layout:

- **With no cards,** the sidebar is just the list.
- **With cards,** an empty gap under the list pushes a rule and the cards down to the pane's last rows. It fits them again when the pane resizes.
- **When they don't all fit** under the list, the oldest fold into one `+N more` line at the top of the stack, and the newest always shows. Enter on `+N more` does nothing.
- **When the list fills the pane,** there's no gap, and all but the newest card fold. The list and the cards scroll together, and `G` reaches the newest.

The keys:

- **`G`** jumps to the newest card, and **`g`** or **`gg`** to the top of the list.
- **`j` and `k`** step over the gap, so `j` on the list's last row goes straight to the cards, and `k` comes back.
- **Enter**, or a double click, on a card lands on its agent's pane, as an agent row does in [the picker](#where-enter-lands). If the pane has closed, it switches to the session.
- **`/`** searches the cards as well as the list.
- **The cursor stays on its row or card** when a card comes or goes. If its own card goes, it moves to the card that takes its place, else the one above, else the list's last row.

**The cards stand in** for the [status-bar segment](#tmux-setup) and the alert's message. A client whose current window has a sidebar shows no segment, `prefix w` hint included, and gets no message. The sound still plays. Close the sidebar, or go to a window without one, and the segment comes back.

### In the sidebar

```
▲ widget/fix-login · claude
  asks: keep the old API?
✓ gadget/main · codex
  done: refactor the parser
● ◉ widget/main · claude
  working: fix flaky test
○ widget/fix-login · teammate
  idle
```

`[` or `]` switches the sidebar to [the agent view](#the-agent-view), and every other open sidebar with it, since the view is shared.

- **Each agent** takes two lines, as a card does: the mark, its session and label, then why. The marks are the cards' ▲ and ✓, with a count for several prompts, and the picker's dots for working and idle.
- **No cards.** The list already shows every agent that needs you or is done, so there's no stack under it. The status-bar segment still hides, as it does for any sidebar.
- **Agents in the sidebar's own session** are listed too, with `◉`, ranked like any other.
- **Switching views** puts the cursor on the top agent, or back in the tree on the current session's row.
- **Arriving puts it on the top agent.** When you come to a window with a sidebar in the agent view, after Enter in another sidebar, a pick in the picker, or any other switch, its cursor goes to the top row, so Enter lands on the next agent that needs you. With the `session-window-changed` hook in [tmux setup](#tmux-setup), that covers switching windows within a session too.
- **Otherwise, the cursor keeps its agent,** as the list re-ranks under it. If its agent goes, it moves to the next one, else the top.

### The binding

```tmux
bind b run-shell "switchboard sidebar --toggle #{pane_id}"
```

`run-shell` gives the command no `$TMUX_PANE`, so the binding passes the pane in `#{pane_id}`, which tmux fills in. It prints nothing unless it fails. Pick any key you like.

### Pinned in every window

```tmux
run-shell -b "switchboard sidebar --pin"
```

`switchboard sidebar --pin` keeps a sidebar in every window, in every session. It opens one in each window that has none, and every window made after gets one too: a new window, a new session, or a pane broken out into a window of its own.

- **No jump.** A new window's sidebar comes from a tmux hook made of tmux commands alone, so tmux splits the window in the same step that makes it, before anything is drawn. The pane you opened never changes width, and switching between windows shows a sidebar already in place.
- **The focus stays** on the pane you opened, not on the sidebar.
- **`prefix b` still hides it,** in that window alone, and the window stays bare until you open the sidebar there again with `prefix b`. That lasts while the window does.
- **A window left with only its sidebar closes,** as when you exit its last shell or kill its last other pane, as it would have without one.
- **A window moved or linked** into another session keeps its sidebar, or stays bare.
- **`switchboard sidebar --unpin`** stops it, and closes every sidebar.
- **What it costs.** Each sidebar is only its fzf, about 10 MB, and its `sh`: switchboard hands its place to fzf once the first list is drawn. A new one draws from the list the other sidebars last drew, with no git status to read, in under 200 ms.

It's kept in the global option `@switchboard-pinned`, and a window you've hidden it in has `@switchboard-sidebar-hidden`. The hooks take slot 70 of `window-linked`, `pane-exited` and `after-kill-pane`, so your own hooks on them stay. `--pin` turns `@switchboard-pinned` on only if it isn't set already, so that a restore can hold it `off`, as below.

### tmux-resurrect

[tmux-resurrect](https://github.com/tmux-plugins/tmux-resurrect) restores a sidebar as a running sidebar with this line:

```tmux
set -g @resurrect-processes '"~switchboard sidebar->switchboard sidebar" "~switchboard __listen->switchboard sidebar"'
```

- **What it matches.** tmux-resurrect saves the command that each pane's shell is running. The sidebar runs under `sh`, first as `<path>/switchboard sidebar`, or `<python> -m switchboard sidebar` as a module, which the first rule matches. Once it has drawn, it becomes fzf, whose command holds its start binding, `<path>/switchboard __listen`, which the second rule matches, whatever wrapper runs fzf. `~` matches anywhere in the command.
- **What it runs.** `->` types plain `switchboard sidebar` into the restored pane's shell, so `switchboard` must be on that shell's `PATH`.
- **The layout** comes back too, so the pane keeps its width and its place.
- **Other programs** go in the same quoted list, such as `'"~switchboard sidebar->switchboard sidebar" "~switchboard __listen->switchboard sidebar" vim'`.

A restored sidebar runs in a shell, so Ctrl-C leaves that shell open where a sidebar from `prefix b` would close its pane. `prefix b` closes either.

With [pinned sidebars](#pinned-in-every-window), a restore must not give each window it makes a new sidebar, since it brings back the saved ones. Two more lines hold pinning off while it restores, and pin again once the restored sidebars have started:

```tmux
set -g @resurrect-hook-pre-restore-all 'tmux set -g @switchboard-pinned off'
set -g @resurrect-hook-post-restore-all 'tmux set -g @switchboard-pinned on \; run-shell -b -d 2 "switchboard sidebar --pin"'
```

A window you'd hidden the sidebar in gets one again after a restore, since tmux-resurrect doesn't keep `@switchboard-sidebar-hidden`.

## States

| Picker | Status bar | State | Means |
|---|---|---|---|
| red dot | ▲ | needs you | A permission prompt or a question is waiting for you: a tool approval, `AskUserQuestion`, a plan to approve, or an MCP server asking for input |
| green dot | ✓ | done | It finished a turn while you were in another session |
| orange dot | | working | It's busy on a turn |
| hollow green dot | | idle | It's waiting for a prompt, and you've seen it |

In the picker, green means finished and a filled dot means you haven't seen it yet.

- **Starting Claude Code** shows it idle at once, before its first prompt. So does `claude --continue` in a restored pane.
- **Sending a prompt** makes an agent working.
- **A permission prompt or a question** makes it needs you. That includes a subagent's, which shows on its lead's pane. **It stays when you visit,** and clears once you answer and the agent carries on, or you send a new prompt.
- **Finishing a turn** makes it done. If a client is already viewing that session, it goes straight to idle with no alert, since you watched it finish.
- **Visiting the session** turns done into idle.
- **Teammates** raise ▲ and alert like any agent, but never become done, since they go idle between messages all the time.
- **Claude Code exiting** clears the state. `/clear` and `/resume` make it idle.

### A slow approved command

After you approve a slow command, such as a test run or a build, ▲ stays until the command finishes, and so does its [card](#cards). Claude Code sends no event between your approval and the end of the tool, so switchboard can't tell that you've answered.

To soften this, your status bar never lists the session you're in, and a sidebar shows no cards for its own session. While you watch the build, nothing shows for it. ▲ only appears if you switch away before it ends. With several clients, each one's status bar leaves out its own session. [The agent view](#the-agent-view) lists every agent, your own session's included, so there ▲ shows until the command ends.

Interrupting a turn sends no event either, so the agent shows working until Claude Code's idle notification turns it idle. The same notification clears a question or permission prompt you dismissed: Claude Code sends it only when nothing is loading and no dialog is on screen.

## Requirements

- **tmux 3.8 or later.** The status-bar segment uses tmux 3.8's theme colours.
- **[fzf](https://github.com/junegunn/fzf) 0.59 or later**, for the picker and the sidebar.
- **A [Nerd Font](https://www.nerdfonts.com)** in your terminal, for the picker's and the sidebar's icons.
- **Python 3.11 or later**, when installing from source.
- **A coding agent**, for agent state. Without one, switchboard is a plain session switcher:
  - **Claude Code**
  - **Codex 0.170 or later**, started with `codex --no-daemon` (see [Codex setup](#codex-setup))
  - **Pi 1.1.0 or later**
- **macOS, for the sound.** It plays through `afplay`. Elsewhere the alert is silent.

## Install

### Homebrew

```sh
brew install wmxscott/tap/switchboard
```

Homebrew installs tmux and fzf too.

### From source

```sh
uv tool install git+https://github.com/wmxscott/switchboard
# or: pipx install git+https://github.com/wmxscott/switchboard
```

## tmux setup

Add these lines to your tmux config:

```tmux
bind w display-popup -E -w 90% -h 80% -d "#{pane_current_path}" switchboard
bind b run-shell "switchboard sidebar --toggle #{pane_id}"
bind Space select-layout -n
set-hook -g client-session-changed 'run-shell -b "switchboard seen #{q:session_name}"'
set-hook -g session-created 'run-shell -b "switchboard refresh"'
set-hook -g session-closed 'run-shell -b "switchboard refresh"'
set-hook -g session-window-changed 'run-shell -b "switchboard refresh"'
set-hook -g client-light-theme 'run-shell -b "switchboard refresh"'
set-hook -g client-dark-theme 'run-shell -b "switchboard refresh"'
run-shell -b "switchboard refresh"
set -g focus-events on
set -g status-right "#{E:@attention}"
set -g status-right-length 80
```

- **`prefix w`** opens the picker in a popup. Pick any key you like.
- **`prefix b`** opens or closes [the sidebar](#the-sidebar).
- **`prefix Space`** picks the next layout, as tmux's own binding does, but through `select-layout -n`, after which the sidebar's hook [keeps it in place](#the-sidebar). Each sidebar sets that hook, in slot 70 of `after-select-layout`, as it starts.
- **`client-session-changed`** runs `switchboard seen` for the session you've switched to, which marks its done agents seen. `#{q:…}` quotes the name for the shell, so names with spaces, quotes or `$` are safe.
- **`session-created` and `session-closed`** refresh when a session comes or goes, so open sidebars add or drop it, and no status bar keeps naming a closed session. Without them, that waits for the next state change.
- **`session-window-changed`** refreshes when you switch windows within a session, so a sidebar in [the agent view](#in-the-sidebar) that you arrive at puts its cursor on the top agent. Without it, that waits for the next redraw.
- **`client-light-theme` and `client-dark-theme`** refresh when your terminal tells tmux it has switched between light and dark mode, so open sidebars [follow it](#the-picker). Not every terminal tells tmux. Without them, or when yours doesn't, a sidebar follows at its next redraw.
- **`switchboard refresh`** fills the status bar when the config loads. After that, every change refreshes it.
- **`focus-events`** lets tmux tell a sidebar that the focus has left its pane, so that its cursor [goes home](#the-sidebar). tmux leaves it off by default. The sidebar sets its own `pane-focus-out` hook on its pane, which stands in for any global one there while it's open.
- **`#{E:@attention}`** shows the segment. switchboard sets `@attention` on each session, as a format with tmux's theme colours, which `E:` expands. To keep an existing `status-right`, add `#{E:@attention}` to it rather than replacing it.
- **`status-right-length`** defaults to 40, which cuts the list short. The segment needs about 60, plus whatever else is on the right.

The segment names sessions, needs you first, then done:

```
▲²✓ widget/fix-login  ✓ gadget/main  ✓² widget/docs
```

- **Each session** sits in the group of its most urgent agent, with a mark for each state its agents are in. Here, two agents in `widget/fix-login` need you and a third is done.
- **A superscript** counts the agents in that state, when there's more than one. A single agent shows a bare mark.
- **When the names don't fit** in about 60 columns, counts included, it switches to counting sessions: `▲ 4 need you  ✓ 3 done  prefix w`.
- **Where a sidebar is open,** the segment hides, `prefix w` hint included: a client whose current window has a sidebar shows none, since the sidebar's [cards](#cards) stand in for it. switchboard builds this into `@attention`, so your config needs nothing more.

## Claude Code setup

The `switchboard` plugin from [ai-toolkit](https://github.com/wmxscott/ai-toolkit) wires the hooks:

```sh
claude plugin marketplace add wmxscott/ai-toolkit
claude plugin install switchboard@ai-toolkit
```

To wire them yourself, add this to `~/.claude/settings.json`:

```json
{
  "hooks": {
    "SessionStart": [
      { "hooks": [{ "type": "command", "command": "switchboard hook SessionStart" }] }
    ],
    "UserPromptSubmit": [
      { "hooks": [{ "type": "command", "command": "switchboard hook UserPromptSubmit" }] }
    ],
    "PreToolUse": [
      {
        "matcher": "AskUserQuestion|ExitPlanMode",
        "hooks": [{ "type": "command", "command": "switchboard hook PreToolUse" }]
      }
    ],
    "PostToolUse": [
      { "hooks": [{ "type": "command", "command": "switchboard hook PostToolUse" }] }
    ],
    "PostToolUseFailure": [
      { "hooks": [{ "type": "command", "command": "switchboard hook PostToolUseFailure" }] }
    ],
    "PermissionRequest": [
      { "hooks": [{ "type": "command", "command": "switchboard hook PermissionRequest" }] }
    ],
    "Notification": [
      { "hooks": [{ "type": "command", "command": "switchboard hook Notification" }] }
    ],
    "Stop": [
      { "hooks": [{ "type": "command", "command": "switchboard hook Stop" }] }
    ],
    "StopFailure": [
      { "hooks": [{ "type": "command", "command": "switchboard hook StopFailure" }] }
    ],
    "SubagentStop": [
      { "hooks": [{ "type": "command", "command": "switchboard hook SubagentStop" }] }
    ],
    "TeammateIdle": [
      { "hooks": [{ "type": "command", "command": "switchboard hook TeammateIdle" }] }
    ],
    "SessionEnd": [
      { "hooks": [{ "type": "command", "command": "switchboard hook SessionEnd" }] }
    ]
  }
}
```

Sessions that are already running may need a restart to pick them up.

`switchboard hook` reads the hook's JSON on stdin and the pane from `$TMUX_PANE`. It never prints, never blocks and always exits 0. A bad payload, or a tmux that doesn't answer, leaves a stale icon at worst, never a broken turn. Outside tmux it does nothing. An event that changes nothing costs one Python start and one tmux call, a few tens of milliseconds.

## Codex setup

The same `switchboard` plugin from [ai-toolkit](https://github.com/wmxscott/ai-toolkit) wires Codex's hooks:

```sh
codex plugin marketplace add wmxscott/ai-toolkit
codex plugin add switchboard@ai-toolkit
```

- **Trust the hooks.** Codex runs a plugin's hooks only once you trust them. Start Codex and review them when it asks, or open `/hooks`. It asks again after an update changes them.
- **Start Codex with `codex --no-daemon`.** Since 0.157, Codex runs its sessions in a shared background daemon by default. The daemon keeps the environment of the terminal that first started it, so its hooks report that terminal's tmux pane. switchboard ignores those events rather than show them on the wrong pane, so only `--no-daemon` sessions are tracked.
- **Codex started inside a Claude Code session** isn't tracked, since it would report Claude's pane.

A Codex session shows in the picker as `codex`. To wire the hooks yourself, run `switchboard hook --agent codex <event>` on SessionStart, UserPromptSubmit, PreToolUse (for `request_user_input`), PermissionRequest, PostToolUse, Stop, SubagentStop, Interrupt and SessionEnd.

The limits:

- **A failed turn** shows working until your next prompt. Codex sends no event for it.
- **An MCP server asking for input** never shows needs you. Codex has no hook for it.
- **The auto-reviewer** can flash needs you for a moment before it approves a call, since Codex asks for permission before the reviewer decides.
- **No agent teams.** Codex has none, so a Codex pane is never a teammate.

## Pi setup

The [ai-toolkit](https://github.com/wmxscott/ai-toolkit) Pi package has a switchboard extension:

```sh
pi install git:github.com/wmxscott/ai-toolkit
```

If you have the package already, `pi update --extensions` picks up the extension. The package also brings skills, other extensions and themes. [Its Pi README](https://github.com/wmxscott/ai-toolkit/blob/main/pi/README.md) shows how to load only part of it.

The extension sends each event to `switchboard hook --agent pi <event>`, with the event as JSON on stdin. It acts only in Pi's terminal UI inside tmux, and never waits for switchboard except briefly when you quit. A Pi session shows in the picker as `pi`.

| Event | State |
|---|---|
| `session_start` | Idle, or working if a run is going |
| `input` | No change: its first line is the task a [done card](#cards) shows |
| `agent_start` | Working |
| `ui_prompt_start`, `ui_prompt_end` | Needs you while an extension's dialog is open |
| `plannotator_opened`, `plannotator_closed` | Needs you while a Plannotator review is open |
| `agent_settled` | Done, or idle if you aborted the run |
| `session_shutdown` | On quit, cleared |

The limits:

- **Needs you** comes only from extension dialogs, such as a permission gate's, and from Plannotator reviews. Pi has no permission prompts of its own, and its built-in waits, such as the trust prompt, `/login` and MCP OAuth, send no event.
- **An extension's custom UI** shows needs you even when it isn't waiting for you.
- **An aborted run** goes idle, not done, and doesn't alert.

## Commands

| Command | |
|---|---|
| `switchboard` | Open the picker. It runs only inside tmux, and exits 1 elsewhere |
| `switchboard hook [--agent NAME] <event>` | An agent's hook, with the event's JSON on stdin. The agent is `claude` by default. See [Claude Code setup](#claude-code-setup) and [Adding an agent](#adding-an-agent) |
| `switchboard state <verb> [--agent NAME]` | Set this pane's agent state, for a tool with no adapter. See [Without an adapter](#without-an-adapter) |
| `switchboard seen [session]` | Turn a session's done agents idle, then refresh. By default, the current session |
| `switchboard refresh` | Rebuild every session's `@attention`, and redraw every open sidebar |
| `switchboard sidebar` | Show [the sidebar](#the-sidebar) in this pane, until Ctrl-C |
| `switchboard sidebar --toggle [PANE]` | Close the sidebar in `PANE`'s window, or open one down the window's left edge. By default, this pane. It prints nothing unless it fails |
| `switchboard sidebar --pin` | Keep a sidebar in every window, new ones included. See [pinned in every window](#pinned-in-every-window) |
| `switchboard sidebar --unpin` | Stop pinning, and close every sidebar |

Outside tmux, the picker and the sidebar commands exit 1 with a message. Every other command exits 0 and does nothing, and `state` still checks its arguments.

### Used by tmuxkit

[tmuxkit](https://github.com/wmxscott/tmuxkit) calls these commands, where tmux fills in `<pane>` and `<session>`:

- `switchboard`
- `switchboard sidebar --toggle <pane>`
- `switchboard sidebar`
- `switchboard seen <session>`
- `switchboard refresh`
- `switchboard --version`
- `switchboard sidebar --pin`, with `@tmuxkit-pin-sidebar on`
- `switchboard sidebar --unpin`

They change only in a major version of switchboard. CI runs `tmuxkit selftest` against every change, with this checkout's `switchboard` first on `PATH`.

## Project labels

Repo headers can carry an icon and a label from switchboard's config file. The file is optional: without it, or if it can't be read, headers show the repo's folder name. switchboard reads it from:

```
~/.config/switchboard/config.toml
```

It follows `$XDG_CONFIG_HOME`. The shape:

```toml
[[groups]]
name = "tools"
icon = "🔧"

[[projects]]
name = "widget"
group = "tools"
path = "~/src/widget"
```

That puts the repo at `~/src/widget` under a `🔧 tools` divider, labelled `🔧 widget`. A project's own `icon` wins over its group's. Groups appear in the order of their `[[groups]]` entries, and a group a project names without an entry comes after them. A project's `path` can be any checkout or worktree of the repo, and labels all of it. Entries without a `name`, or with a relative `path`, are skipped.

Before 1.5.0, switchboard read [herdr-projects](https://github.com/wmxscott/herdr-projects)' project list instead. That list has the same shape, so copying it keeps your labels:

```sh
mkdir -p ~/.config/switchboard
cp ~/.config/herdr/plugins/config/herdr-projects/projects.toml ~/.config/switchboard/config.toml
```

## Configuration

| Variable | |
|---|---|
| `SWITCHBOARD_THEME` | The picker's colours: `light`, `dark` or `auto`. `auto`, the default, follows [theme-monitor](https://github.com/wmxscott/theme-monitor)'s trigger file, `$XDG_DATA_HOME/theme-monitor/theme-change.trigger`, else, inside tmux, the mode your terminal reports to tmux (`#{client_theme}`), else macOS's setting, else light. switchboard never sets it itself, so a value you see is one you set |
| `SWITCHBOARD_SOUND` | The alert's sound file. Empty turns the sound off. By default, macOS's Glass sound. The hook plays it, so set it where Claude Code will see it, such as your shell profile |
| `XDG_CONFIG_HOME` | Where the [config file](#project-labels) is looked for, instead of `~/.config` |
| `XDG_STATE_HOME` | Where [your own order](#your-own-order) and your folds are kept, instead of `~/.local/state` |
| `CLAUDE_CONFIG_DIR` | Where Claude Code keeps its team configs, which tell a teammate's pane from its lead's. By default, `~/.claude` |

## How sessions map to worktrees

switchboard follows [wkt](https://github.com/wmxscott/wkt)'s rule. A session belongs to:

1. The worktree in its `@wkt-worktree` session option. wkt sets it on every session it opens.
2. Otherwise, the worktree that contains the session's folder (`session_path`). This covers sessions you made yourself.
3. Otherwise, the worktree of the session's first pane that's in one, by window then pane, leaving out sidebars. This covers sessions restored by tmux-resurrect, which drops `@` options and gives each session its first pane's folder: with [pinned sidebars](#pinned-in-every-window), a sidebar's `~`.

Worktrees are grouped by their git common dir, so two repos in folders with the same name never mix, and a `.bare` layout groups like any other. wkt names sessions `<repo>/<branch>`. The picker shows the branch, so the session's name doesn't matter there, but the status bar and the alert use it.

A session none of these find a worktree for, such as one whose panes are all in `~`, goes in "other".

## Adding an agent

Each agent has an adapter: a module, `src/switchboard/agents/<name>.py`, that turns the agent's events into changes to its pane's state. Adding an agent takes that module and its tests, and nothing else in switchboard. The agent's own side, its hooks or extension, ships with the agent or a plugin, not here.

### How an event arrives

1. The agent runs `switchboard hook --agent <name> <event>` from its own pane, with the event as a JSON object on stdin. Without an `<event>` argument, the payload's `hook_event_name` names it.
2. switchboard imports `switchboard.agents.<name>`. An unknown name does nothing.
3. The adapter turns the event into verbs. switchboard reads the pane once, applies the verbs, and writes once if anything changed. A change to needs you or done alerts when no client is viewing the session, and every change refreshes the status bar.

- **The pane guard.** For any agent but Claude, an event counts only if the hook runs inside the pane, as a descendant of the pane's process. Otherwise it's dropped, so an agent that runs its hooks from a daemon never writes to the wrong pane.
- **In order.** Each call takes a few tens of milliseconds. An integration that mustn't block, such as an extension, can run it in the background, one call at a time, so the events keep their order.

### The adapter

An adapter module has:

- **`HANDLED`:** the event names it acts on. Any other event is dropped before tmux is touched.
- **`verbs(event, payload, state)`:** the verbs the event applies to its pane, as a list, in order. `payload` is the event's JSON object. `state` is the pane's `core.State` as stored: `pane`, `role`, `turn`, and `pending`, a tuple of keys. On a pane with nothing stored, `role` and `turn` are empty, and the verbs treat it as an idle lead.
- **`early(event, payload)`, optional:** decides from the event alone, before the pane is read. `[]` drops the event, `[core.END]` ends the agent, other verbs apply after the read, and `None` hands the event to `verbs`.

The verbs, from `switchboard.core`:

| Verb | Does |
|---|---|
| `START` | A new agent process: a lead, idle, with nothing pending, no task and no session id |
| `session(id)` | Record the agent's own session id in `@switchboard-session-id`. Pass the payload's field as it comes: an id that isn't letters, digits, `_`, `.` and `-` changes nothing. Never pass a subagent's |
| `WORKING`, `IDLE` | Set the turn, keeping its task |
| `working(task)` | Set the turn working, with its task: the line of the prompt that started it |
| `DONE` | Set the turn done, or idle when a client is viewing the session or the pane is a teammate. The task is kept |
| `needs(key, reason)` | Add a pending prompt, with why it needs you. The agent needs you while any is pending. The key is `lead` for the agent's own, or a subagent's id |
| `resolve(key)` | Remove a pending prompt. `RESOLVE_ALL` removes every one |
| `TEAMMATE` | Mark the pane an agent-team teammate |
| `END` | The agent has gone: unset every `@switchboard-*` option |

**Reasons and the task.** An agent's card says why it needs you, such as `run: npm test`, or what it finished, from its task. The adapter gives both, from the event's payload: a reason with `needs(key, reason)`, and the prompt's first line with `working(task)`. Pass the text as it comes, and switchboard makes it one line and caps it. Pass `""` when a field is missing or isn't a string, so a renamed field gives a plain card, `needs you` or `done`, and never an error. The same reason again for a pending key changes nothing, but a new one replaces it and counts as a new prompt, so a repeated event mustn't swap a reason for a vaguer one. Without an adapter, `switchboard state` takes them as [`--reason` and `--task`](#without-an-adapter).

For example, `src/switchboard/agents/acme.py`, for an agent whose plugin sends `start`, `prompt`, `ask`, `answer`, `stop` and `exit`:

```python
"""Acme: the events its plugin forwards, each with its fields on stdin."""

from __future__ import annotations

from switchboard import core
from switchboard import panestate as ps

HANDLED = frozenset({"start", "prompt", "ask", "answer", "stop", "exit"})


def early(event: str, payload: dict) -> list[core.Verb] | None:
    return [core.END] if event == "exit" else None


def verbs(event: str, payload: dict, state: core.State) -> list[core.Verb]:
    match event:
        case "start":
            return [core.START]
        case "prompt":
            return [core.working(ps.first_line(payload.get("text"))), core.RESOLVE_ALL]
        case "ask":
            return [core.needs("lead", ps.first_line(payload.get("question")))]
        case "answer":
            return [core.resolve("lead")]
        case "stop":
            return [core.RESOLVE_ALL, core.DONE]
    return []
```

`ps.first_line` is the first line of a string that isn't blank, and `""` for anything else. `claude.py`, `codex.py` and `pi.py` in the same folder are fuller examples. `codex.py` reuses Claude's mapping and changes only what differs, and its `Interrupt` reads `state.turn`.

### Registering it

There's no list to add it to. `switchboard hook --agent acme` imports `switchboard.agents.acme`, so the module's name is the agent's name, and the picker shows it on the agent's rows. It must be a valid Python identifier that doesn't start with `_`.

### The contract

`switchboard hook` never prints and always exits 0 at runtime, so it can never break an agent's turn. Some agents pass a hook's output to the model, so this matters. switchboard swallows anything an adapter raises, and drops the event. An adapter keeps the rest of the contract:

- **It never prints.**
- **It never runs tmux.** switchboard makes the one read and the one write.
- **It's fast.** It runs on every event, often on every tool call, so it imports little and does no slow work.

### Tests

An adapter's tests go in `tests/agents/test_<name>.py`. The `drive` fixture in `tests/agents/conftest.py` sends events through `switchboard hook --agent <name>`, against stub `tmux` and `ps`:

- **`drive(name, field)`** returns a `Driver` for the agent, whose payloads carry the event's name in `field`.
- **`stored(state, viewed=False, inside=True, reasons=None, task="", session_id="")`** sets the pane's stored state, written `role:turn:pending`, as in `lead:working:lead`. `viewed` puts a client on the pane's session, and `inside=False` runs the hook outside the pane. `reasons`, a dict of key to reason, `task` and `session_id` are stored too.
- **`fire(event, **fields)`** sends the event, with `fields` in its payload.
- **`after()`** is the state written, or `None` for no write. It also checks that the write labels the pane with the agent.
- **`reasons()` and `task()`** are the reasons and the task written, or `None` for no write.
- **`written()`, `calls()` and `alerts()`** return the options written, the tmux calls and the alerts sent.

```python
import pytest


@pytest.fixture
def acme(drive):
    return drive("acme", "event")


@pytest.mark.parametrize(
    ("event", "before", "expected"),
    [
        ("start", "lead:working:lead", "lead:idle:"),
        ("prompt", "lead:done:", "lead:working:"),
        ("ask", "lead:working:", "lead:working:lead"),
        ("stop", "lead:working:lead", "lead:done:"),
        ("stop", "lead:done:", None),
    ],
)
def test_event_mapping(acme, event, before, expected):
    acme.stored(before)
    acme.fire(event)
    assert acme.after() == expected


def test_unknown_events_never_call_tmux(acme):
    acme.fire("compact")
    assert acme.calls() == []


def test_events_from_outside_the_pane_are_dropped(acme):
    acme.stored("lead:idle:", inside=False)
    acme.fire("prompt")
    assert acme.after() is None
```

Cover every event the adapter handles, the events it drops, and an event from outside the pane. `tests/agents/test_codex.py` and `tests/agents/test_pi.py` are complete examples.

### Without an adapter

A script, or a tool that knows its own state at each point, can skip the adapter and set the state from its pane:

```sh
switchboard state working --task 'make test' --agent build
make test
switchboard state done --agent build
```

- **The verbs** are `start`, `working [--task TEXT]`, `done`, `idle`, `needs KEY [--reason TEXT]`, `resolve KEY`, `resolve all` and `end`, as above. `end` stops tracking the pane.
- **`--reason` and `--task`** give a [card](#cards) its second line. `--reason` says why the pane needs you, as in `needs lead --reason 'deploy to prod?'`, and `--task` is what a done card shows, here `done: make test`. Each goes right after its verb, and its key for `needs`, with its text as one argument. Without them, a card says `needs you` or `done`.
- **`--agent`** labels the pane in the picker. Without it, the label is `claude`. Any other name turns on the pane guard, so run `state` from inside the pane.
- **The contract** is the hook's: it never prints and always exits 0 at runtime. Only malformed arguments exit 2, with one line on stderr.

Write an adapter instead when the state depends on the event's payload or on the stored state, such as a subagent's prompt or an interrupt, or when other people will use the integration.

## Development

```sh
uv sync
uv run pytest
uv run ruff check && uv run ruff format --check
```

The tests run against a temporary `HOME`, with stub `tmux`, `fzf` and `afplay` first on `PATH`, so they never touch a real tmux server, fzf, Claude Code or your files. To try a change against real tmux, use a throwaway server, such as `tmux -L test -f /dev/null`, and kill it afterwards.

## License

[MIT](LICENSE)
