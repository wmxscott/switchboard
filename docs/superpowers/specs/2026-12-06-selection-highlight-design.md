# Selection highlight: the active session gets the band

## Why

Today the cursor row gets fzf's grey band, and the session you're in gets a small green ◉. The
band is the more prominent of the two, so the eye reads it as "where I am", and it's wrong
whenever the cursor has moved or the sidebar is idle. The strong mark should mean "where I am".

## What changes

- **Active session row:** a strong full-width band (Catppuccin surface1: Latte `#bcc0cc`, Macchiato
  `#494d64`), name in bold. The green ◉ goes; its column goes with it.
- **Cursor row:** a lighter band that switchboard sets itself through fzf's `bg+` (Latte `#e6e9ef`,
  Macchiato a step between base and surface0), in both picker and sidebar, so it no longer depends
  on fzf's defaults or the user's `FZF_DEFAULT_OPTS`.
- **The light band only shows while switchboard has focus.** The popup always has it. The sidebar,
  when its pane loses focus, moves its cursor onto the active session's row, where the strong band
  covers the light one; on focus it stays there, so navigation starts from where you are.

## Approaches

1. **Park the cursor on the active row when unfocused** (picked). The active row's band is painted
   into the row's text as an ANSI background, which fzf keeps under its cursor (checked with fzf
   0.75). Cheap and flicker-free; the cost is that leaving the sidebar loses your place, which the
   user accepted.
2. **Restart fzf with no cursor colour on each focus change.** Keeps your place, but the sidebar
   blinks every time focus enters or leaves it.
3. **Draw the cursor ourselves, reloading the list on every move.** Full control, but each `j`/`k`
   costs a switchboard run; too laggy.

## How

- `picker._worktree` paints the active row's background and pads it to the list's full width, so
  fzf's light band doesn't show past the text. The sidebar knows its width already; the picker
  works its list width out from the pane's width and the preview's 60%.
- Both fzf commands get `--color=bg+:…` from `theme.PALETTE`, so a theme restart picks the right one.
- The sidebar sets pane-scoped tmux hooks on its own pane at start (`set-hook -p
  pane-focus-out`, `pane-focus-in`), which call switchboard to move fzf's cursor to the active
  session's row through the port it already listens on. No change to the user's tmux config.
  Checked: pane-scoped focus hooks fire on tmux 3.8 with a client attached.

## Left to the builder

- fzf's two leftmost columns (pointer and marker) still take the light band on the parked row; hide
  the pointer while unfocused (`change-pointer`) if it reads as a stray cursor.
- The dark-mode cursor shade: pick by eye against Macchiato base.
- Tests in `tests/test_picker.py` and `tests/test_sidebar.py` for the painted row, the colour args and
  the focus hooks.

## Revised after trying it

Two greys left a faint strip at the left of the current session's band whenever the cursor sat on
it: fzf paints its pointer and marker columns in the cursor's colour, and the band can't reach them.
Dropping fzf's pointer removed the strip but lost the pointer. The final look:

- **Current session:** the band, and nothing else: a green bar beside it was tried and dropped.
- **Cursor:** the same grey, through fzf's `bg+`, told apart by fzf's own pointer as before.
- Idle, the sidebar still parks the cursor on the current session, so one band shows.
