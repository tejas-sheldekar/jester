# Jester for Linux

A floating, animated court jester that watches your [Claude Code](https://claude.com/claude-code) sessions and taps you
on the shoulder when something needs you. It runs entirely on your machine and needs no account or server. This build
targets X11 window managers (developed on i3 with picom) and runs the app as a systemd user service.

- **done**: a prompt finished while you were in another window
- **idle**: a finished session has been sitting unattended for 3 min
- **needs your OK**: a session is blocked on a permission prompt for more than 20 s
- **resume**: you come back to a project after a break and get what you were doing and the next step (Haiku summary)
- **parked**: sessions that closed mid-task
- **break**: after 50 min of continuous work

While Claude works, the bot only changes pose. It speaks only when something is done or needs you.

## Install

Requires Linux with X11, systemd (user session), Go 1.23+ (to build the hook), the system `/usr/bin/python3` with the
GTK bindings, and Claude Code. Run from a clone of this repo:

```bash
cd linux
./install.sh
```

`install.sh` builds `jester-hook` into `~/.local/bin`, copies the app to `~/.local/share/jester/linux/jester_linux` and the
bot packs from [`../packs`](../packs) to `~/.local/share/jester/bots`, links `jester` into `~/.local/bin` (make sure that is
on your `PATH`), writes the user unit `~/.config/systemd/user/jester.service` and enables it. At the end it asks whether to
add the Claude Code hooks for you (`jester hooks install`); say no and nothing in your Claude settings changes.

Options: `--no-systemd` (skip the unit; run the app by hand with
`cd ~/.local/share/jester/linux && /usr/bin/python3 -m jester_linux`), `--hooks` / `--no-hooks` (do not ask),
`--prefix DIR` or `PREFIX=DIR` (install into `DIR/bin` and `DIR/share/jester` instead of `~/.local`). Everything honours `$HOME`.

The installer never edits your i3 or picom config. It prints these lines for you to add.

**i3**: the user service needs your display, and the unit is skipped until it has one:

```
exec --no-startup-id systemctl --user import-environment DISPLAY XAUTHORITY && systemctl --user restart jester.service
bindsym $mod+Shift+j exec --no-startup-id ~/.local/bin/jester toggle     # optional: hide/show
```

**picom**: no shadow or fade for the mascot window (window class `Jester`). Older picom:

```
shadow-exclude = [ "class_g = 'Jester'" ];
fade-exclude = [ "class_g = 'Jester'" ];
```

picom v12+ uses rules; add a rule for the same class that sets `shadow = false`, `fade = false` and no animations, using
the animation syntax of your picom version.

## Hooks

One command adds them:

```bash
jester hooks install     # also: jester hooks status | jester hooks uninstall
```

It edits `settings.json` in `$CLAUDE_CONFIG_DIR` (default `~/.claude`), **appends** to any hooks you already have,
backs the file up first (`settings.json.bak-<time>`), and does nothing if Jester's hooks are already there. New Claude
Code sessions pick the hooks up. Then run `jester demo` to watch a fake session walk through every state.

To add them by hand instead:

| Event | Matcher | Command |
|---|---|---|
| SessionStart, UserPromptSubmit, Notification, Stop, SessionEnd | (none) | `~/.local/bin/jester-hook <Event>` |
| PreToolUse, PostToolUse, PostToolUseFailure | `*` | `~/.local/bin/jester-hook <Event>` |

Each entry looks like `{"type": "command", "command": "/home/you/.local/bin/jester-hook Stop", "timeout": 3}`.
Use the absolute path of your home directory (hooks do not expand `~` reliably).

## Use

```
jester on | off | status | hooks install|uninstall|status | add <text> | hub setup|status|forget
       bot <name> | bots | forget | demo | voice off|away|always|test|status
       size small|medium|large|NUMBER | hide | show | toggle
```

- `off` stops the service and turns the hooks into no-ops; `on` brings both back. Both use `systemctl --user` on
  `jester.service`; if the unit is not installed the command says so.
- `demo` walks a fake session through every state.
- `size` sets `size` in the config (small 0.75, medium 1.0, large 1.4, or a number from 0.5 to 2.5).
- `hide`, `show` and `toggle` set `hidden` in the config; the app polls that file.

Config: `~/.config/jester/config.json`

```json
{ "bot": "jester", "size": 1.0, "hidden": false, "voice": "away" }
```

## How it works

```
Claude Code hook --stdin JSON--> jester-hook --> ~/.cache/jester/sessions/<id>.json
                                                      | (polled)
                                                      v
                                      jester.service: rules -> pose + bubble
                                                      | on Stop
                                                      v
                         claude -p --model haiku  -->  ~/.cache/jester/projects/<project>.json
```

- **`jester-hook`** (Go, standard library only, about 2 ms): never blocks or alters a tool call, never prints (except the
  block decision for hub notes), runs no subprocesses and always exits 0. It records state, a short detail and the project.
  Session ids are validated before they are used as file names; files are `0600` in a `0700` directory, written atomically.
- **Window host.** Once per session the hook records where it runs, from `/proc`: `ancestors` (parent pids, nearest
  first, at most 30), `window_id` (from `$WINDOWID`, 0 if unset), `host_pid` (the outermost ancestor that is not systemd,
  i3 or a login/session manager) and `host_app` (`$TERM_PROGRAM`, else that process's name). The app uses them to
  find the window to focus when you click the bubble.
- **Summaries** run in the app, not the hook: `claude -p --model haiku --no-session-persistence --setting-sources "" --tools ""`
  with `JESTER_CHILD=1`, so the summarizer's own hooks are skipped. Everything stays in `~/.cache/jester`.

## Make your own bot

A bot pack is a folder in `~/.config/jester/bots/<name>/` with a `bot.json`; the bundled packs are in
[`../packs`](../packs). The format is the same as on macOS, see [`../mac/README.md`](../mac/README.md#make-your-own-bot).
Switch with `jester bot <name>`.

## Optional: hub

Jester also works as a personal reminder and memory sidekick if you run a small HTTP service (a "hub"). Everything
below is off until you configure one; the Claude Code companion needs none of it.

```bash
jester hub setup https://your-hub.example.com   # saves the URL, prompts (hidden) for a device token
jester hub status
jester add "call mom tomorrow 6pm"               # queue a note; the app sends it within ~10 s
```

The token goes into the Secret Service keyring (`secret-tool`, service `jester-hub`) when `secret-tool` is installed
(package `libsecret-tools`), else into `~/.config/jester/token` with mode 0600. It is never passed on a command line.
Typing `jester: buy milk` in a Claude Code prompt queues the note and keeps it out of the Claude conversation.
The API the hub must implement is in [`../docs/HUB_API.md`](../docs/HUB_API.md).

## Uninstall

```bash
./uninstall.sh            # asks about the Claude hooks; --purge also deletes ~/.cache/jester and ~/.config/jester
```

It stops and removes the user unit, `jester`, `jester-hook` and `~/.local/share/jester`. Remove the i3 and picom lines you
added by hand.

## Develop

```bash
cd linux/hook && go vet ./... && go test ./...
python3 -m unittest discover -s linux/tests -p 'test_*.py'
```
