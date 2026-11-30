"""Session watcher and nudge rules for the Linux mascot. Pure Python: no GTK, no X, no subprocesses.

Port of the macOS controller (mac/app/main.swift, class Mascot: poll / onEvent / rules / computeDisplay /
dismissTop / bubbleClicked). Every decision takes `now` as an argument so it can be tested without a clock.

Input contract: ~/.cache/jester/sessions/<session_id>.json written by the hook. Fields used here:
  session_id, project, cwd, state (idle thinking working waiting done error ended), detail, ts, tool, event,
  waiting_since, done_at, host_app, and on Linux also ancestors (parent pids, nearest first) and window_id.

The app (GTK shell) feeds sessions in, asks for a Display (pose, bubble text, click target), and runs the side
effects (sound, voice) for the reminders this module reports through drain_new_reminders().
"""
from __future__ import annotations

import json
import os
import random
import re
from typing import Callable, Dict, Iterable, List, Optional

# Mac timings (seconds)
MAX_FILE_AGE = 7 * 86400        # session files older than this are deleted
FRESH_EVENT = 5                 # a file already present at start-up only counts if this recent
STREAK_GAP = 600                # no events for this long ends a work streak
WAIT_NUDGE_AFTER = 20           # "needs your OK" after waiting this long ...
WAIT_NUDGE_REPEAT = 120         # ... repeated at most this often
IDLE_AFTER = 180                # finished session left unattended (config idle_remind_after)
BREAK_AFTER = 50 * 60           # break nudge after this much continuous work
NON_STICKY_TTL = 25             # non-sticky reminders expire
LIVE_WINDOW = 30 * 60           # sessions considered for the pose
DONE_POSE = 20                  # "done" pose lasts this long, then idle
IDLE_TO_SLEEP = 5 * 60          # idle pose turns into sleep
ERROR_POSE = 8                  # error pose lasts this long, then working
QUIET_FROM, QUIET_UNTIL = 23, 7  # quiet hours: no sound, no voice
AWAY_IDLE = 60                  # "away" modes: user idle this long counts as away

STATES = ("idle", "thinking", "working", "waiting", "done", "error", "remind", "sleep")
SESSION_ID_RE = re.compile(r"^[A-Za-z0-9._-]+$")


def _num(v, default=0.0) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return default
    return float(v)


def _opt_num(v) -> Optional[float]:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return float(v)


def _str(v, default="") -> str:
    return v if isinstance(v, str) else default


class Session:
    """One Claude Code session as written by the hook."""

    __slots__ = ("id", "project", "cwd", "state", "detail", "ts", "tool", "event", "host_app", "host_pid",
                 "waiting_since", "done_at", "ancestors", "window_id", "raw")

    def __init__(self, d: dict):
        self.raw = d if isinstance(d, dict) else {}
        d = self.raw
        self.id = _str(d.get("session_id"))
        self.project = _str(d.get("project"), "?") or "?"
        self.cwd = _str(d.get("cwd"))
        self.state = _str(d.get("state"), "idle") or "idle"
        self.detail = _str(d.get("detail"))
        self.ts = _num(d.get("ts"))
        self.tool = _str(d.get("tool"))
        self.event = _str(d.get("event"))
        self.host_app = _str(d.get("host_app"))
        self.host_pid = int(_num(d.get("host_pid")))
        self.waiting_since = _opt_num(d.get("waiting_since"))
        self.done_at = _opt_num(d.get("done_at"))
        anc = d.get("ancestors")
        self.ancestors = [int(p) for p in anc if isinstance(p, int) and not isinstance(p, bool) and p > 1] \
            if isinstance(anc, list) else []
        self.window_id = int(_num(d.get("window_id")))

    @property
    def host_name(self) -> str:
        base = os.path.basename(self.host_app)
        return base[:-4] if base.endswith(".app") else base

    def __repr__(self):
        return "Session(%s %s %s)" % (self.id, self.project, self.state)


def load_sessions(directory: str, now: float, prune: bool = True) -> Dict[str, Session]:
    """Read every <id>.json in the sessions directory. Files older than 7 days are deleted (prune=True)."""
    out: Dict[str, Session] = {}
    try:
        names = os.listdir(directory)
    except OSError:
        return out
    for f in names:
        if not f.endswith(".json"):
            continue
        p = os.path.join(directory, f)
        try:
            with open(p, encoding="utf-8") as fh:
                d = json.load(fh)
        except (OSError, ValueError):
            continue
        if not isinstance(d, dict):
            continue
        s = Session(d)
        if not s.id or not SESSION_ID_RE.match(s.id):
            continue
        if now - s.ts > MAX_FILE_AGE:
            if prune:
                try:
                    os.remove(p)
                except OSError:
                    pass
            continue
        out[s.id] = s
    return out


class Reminder:
    __slots__ = ("key", "text", "session_id", "sticky", "created")

    def __init__(self, key: str, text: str, session_id: Optional[str], sticky: bool, created: float):
        self.key, self.text, self.session_id, self.sticky, self.created = key, text, session_id, sticky, created

    def __repr__(self):
        return "Reminder(%s)" % self.key


class Display:
    """What the shell shows: pose, optional bubble text, the tool (for the rig), and the click target session."""

    __slots__ = ("state", "text", "tool", "target")

    def __init__(self, state: str, text: Optional[str], tool: str, target: str):
        self.state, self.text, self.tool, self.target = state, text, tool, target

    def __repr__(self):
        return "Display(%s, %r, target=%s)" % (self.state, self.text, self.target)


def clean_title(t: str) -> str:
    """Claude Code puts a spinner glyph in front of the terminal title; drop it and shorten."""
    x = (t or "").strip()
    if x and not x[0].isalnum():
        x = x[1:].strip()
    return x[:41] + "…" if len(x) > 42 else x


def default_where(s: Session) -> str:
    return s.project + (" (%s)" % s.host_name if s.host_name else "")


class Controller:
    """Mascot decisions. Set `where` and `user_is_in` to the shell's window knowledge (defaults: none)."""

    def __init__(self):
        self.sessions: Dict[str, Session] = {}
        self.prev_state: Dict[str, str] = {}
        self.reminders: List[Reminder] = []
        self.idle_issued = set()
        self.last_event_at = 0.0
        self.streak_start = 0.0
        self.last_break_nudge = 0.0
        self.last_wait_nudge: Dict[str, float] = {}
        self.transient_text: Optional[str] = None
        self.transient_until = 0.0
        self.shown_state_key = ""
        self.dismissed_state_key = ""
        self.show_activity = False
        self.idle_after = float(IDLE_AFTER)
        self.where: Callable[[Session], str] = default_where
        self.user_is_in: Callable[[Session], bool] = lambda s: False
        # seams for features not ported yet (resume summaries, parked work): called, do nothing by default
        self.on_resume: Callable[[Session, float], None] = lambda s, now: None
        self.on_needs_summary: Callable[[Session], None] = lambda s: None
        self._new: List[Reminder] = []

    # ------------------------------------------------------------------ config
    def configure(self, cfg: dict) -> None:
        self.show_activity = cfg.get("show_activity") is True
        v = cfg.get("idle_remind_after")
        self.idle_after = float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0 else float(IDLE_AFTER)

    # ------------------------------------------------------------------ input
    def update(self, fresh: Dict[str, Session], now: float) -> None:
        """One poll: feed the current session files, fire events for changed ones, apply the nudge rules."""
        for sid, s in fresh.items():
            old = self.sessions.get(sid)
            if old is None or old.ts != s.ts:
                self.on_event(s, old, now)
        self.sessions = dict(fresh)
        self.rules(now)

    def on_event(self, s: Session, previous: Optional[Session], now: float) -> None:
        was = self.prev_state.get(s.id)
        self.prev_state[s.id] = s.state
        if previous is None and now - s.ts > FRESH_EVENT:
            return                          # old file at start-up: no fanfare
        if self.last_event_at > 0 and now - self.last_event_at > STREAK_GAP:
            self.on_resume(s, now)
        if self.last_event_at == 0 or now - self.last_event_at > STREAK_GAP:
            self.streak_start = now
        self.last_event_at = now

        if s.state == "idle" and s.event == "SessionStart":
            self.on_resume(s, now)
        if s.state in ("thinking", "working"):
            # the user is engaged with this session again: drop its stale reminders
            self.reminders = [r for r in self.reminders
                              if not (r.session_id == s.id and (r.key.startswith("done") or r.key.startswith("idle")))]
        if s.state == "done" and was != "done":
            if not self.user_is_in(s):
                self.add_reminder(Reminder("done:%s" % s.id, "✓ done: %s" % self.where(s), s.id, True, now))
            if s.raw.get("needs_summary") is True:
                self.on_needs_summary(s)
        if s.state == "ended":
            self.reminders = [r for r in self.reminders if not (r.session_id == s.id and not r.key.startswith("parked"))]

    def rules(self, now: float) -> None:
        # waiting for permission > 20 s while you are elsewhere: nudge, repeat every 2 min
        for s in list(self.sessions.values()):
            if s.state != "waiting" or s.waiting_since is None or now - s.waiting_since <= WAIT_NUDGE_AFTER:
                continue
            last = self.last_wait_nudge.get(s.id, 0.0)
            if not self.user_is_in(s) and now - last > WAIT_NUDGE_REPEAT:
                self.last_wait_nudge[s.id] = now
                self.add_reminder(Reminder("wait:%s" % s.id, "⏳ needs your OK: %s" % self.where(s), s.id, True, now))
        # waiting cleared: drop its reminder
        self.reminders = [r for r in self.reminders
                          if not (r.key.startswith("wait:") and r.session_id
                                  and (self.sessions.get(r.session_id) is None
                                       or self.sessions[r.session_id].state != "waiting"))]
        # finished session left idle while you are elsewhere: one nudge per finished turn
        for s in list(self.sessions.values()):
            if s.state != "done" or s.done_at is None or now - s.done_at <= self.idle_after:
                continue
            key = "idle:%s:%d" % (s.id, int(s.done_at))
            if key in self.idle_issued or self.user_is_in(s):
                continue
            self.idle_issued.add(key)
            self.reminders = [r for r in self.reminders if not (r.session_id == s.id and r.key.startswith("done"))]
            self.add_reminder(Reminder(key, "💤 idle %dm: %s" % (int((now - s.done_at) / 60), self.where(s)), s.id, True, now))
        # break nudge after a 50 min streak
        if (self.streak_start > 0 and now - self.last_event_at < STREAK_GAP and now - self.streak_start > BREAK_AFTER
                and now - self.last_break_nudge > BREAK_AFTER):
            self.last_break_nudge = now
            self.add_reminder(Reminder("break", "☕ 50 min straight. Stretch, water, eyes off the screen?", None, False, now))
        # non-sticky reminders expire
        self.reminders = [r for r in self.reminders if r.sticky or now - r.created <= NON_STICKY_TTL]

    # ------------------------------------------------------------------ output
    def display(self, now: float) -> Display:
        live = [s for s in self.sessions.values() if s.state != "ended" and now - s.ts < LIVE_WINDOW]
        primary = max(live, key=lambda s: s.ts) if live else None
        state, text, tool, target = "sleep", None, "", ""
        if primary is not None:
            p = primary
            state, tool, target = p.state, p.tool, p.id
            self.shown_state_key = "%s|%r" % (p.id, p.ts)
            if state == "done" and p.done_at is not None and now - p.done_at > DONE_POSE:
                state = "idle"
            if state == "idle" and now - p.ts > IDLE_TO_SLEEP:
                state = "sleep"
            if state == "error" and now - p.ts > ERROR_POSE:
                state = "working"
            if state == "done":
                text = "%s: done ✓" % p.project
            elif self.show_activity:
                if state == "thinking":
                    text = "%s: thinking…" % p.project
                elif state == "working":
                    text = "%s: %s" % (p.project, p.detail)
                elif state == "waiting":
                    text = "%s: %s" % (p.project, p.detail or "waiting for you")
                elif state == "error":
                    text = "%s: hmm, %s" % (p.project, p.detail)
        else:
            self.shown_state_key = ""
        if self.shown_state_key and self.shown_state_key == self.dismissed_state_key:
            text = None                     # the user dismissed this status line
        waiting = [s for s in live if s.state == "waiting"]
        if waiting and state != "waiting":
            # a blocked session outranks the latest one: pose and click both go to it
            state = "waiting"
            target = max(waiting, key=lambda s: s.ts).id
        if self.reminders:
            r = self.reminders[-1]
            target = r.session_id or ""
            text = r.text
            if state in ("sleep", "idle", "done"):
                state = "done" if r.key.startswith("done") else "remind"
            n = len(self.reminders)
            text += "\n(+%d more · click: open · right-click: dismiss)" % (n - 1) if n > 1 \
                else "\n(click: open · right-click: dismiss)"
        if self.transient_text is not None and now < self.transient_until:
            text = self.transient_text
            if state == "sleep":
                state = "idle"
        if state == "sleep" and self.reminders:
            state = "remind"
        return Display(state, text, tool, target)

    def drain_new_reminders(self) -> List[Reminder]:
        out, self._new = self._new, []
        return out

    # ------------------------------------------------------------------ actions
    def add_reminder(self, r: Reminder) -> None:
        self.reminders = [x for x in self.reminders if x.key != r.key]
        self.reminders.append(r)
        self._new.append(r)

    def say(self, text: str, secs: float, now: float) -> None:
        self.transient_text, self.transient_until = text, now + secs

    def focus_changed(self, session_ids: Iterable[str]) -> None:
        """The user focused the window of these sessions: their done / wait / idle reminders are served."""
        ids = set(session_ids)
        if not ids:
            return
        self.reminders = [r for r in self.reminders
                          if not (r.session_id in ids and r.key.split(":", 1)[0] in ("done", "wait", "idle"))]

    def dismiss_top(self, now: float) -> str:
        """Right-click on the bubble: drop the top reminder, else the transient message, else the status line."""
        if self.reminders:
            return "reminder:" + self.reminders.pop().key
        if self.transient_until > now:
            self.transient_until = 0.0
            return "message"
        self.dismissed_state_key = self.shown_state_key
        return "status"

    def bubble_clicked(self, now: float) -> str:
        """Click on the bubble: pop the top reminder and return the session to jump to ("" = none)."""
        if self.reminders:
            r = self.reminders.pop()
            return r.session_id or ""
        return self.display(now).target

    def bot_clicked(self, now: float) -> str:
        """Click on the character (no hub on Linux yet): same as the bubble, else jump to the shown session."""
        return self.bubble_clicked(now)

    def clear_reminders(self) -> None:
        self.reminders = []

    def live_sessions(self, now: float, window: float = 12 * 3600) -> List[Session]:
        live = [s for s in self.sessions.values() if s.state != "ended" and now - s.ts < window]
        return sorted(live, key=lambda s: -s.ts)


# ---------------------------------------------------------------------- sound / voice policy
def quiet(hour: int) -> bool:
    return hour >= QUIET_FROM or hour < QUIET_UNTIL


def sfx_allowed(cfg: dict, hidden: bool, hour: int, idle_seconds: Optional[float]) -> bool:
    """config "sfx": on (default) | away | off. Silent in quiet hours and while hidden.
    "away" plays only when the user has been idle 60+ s; unknown idle time counts as present."""
    mode = cfg.get("sfx") if isinstance(cfg.get("sfx"), str) else "on"
    if mode == "off" or hidden or quiet(hour):
        return False
    return mode == "on" or (idle_seconds is not None and idle_seconds > AWAY_IDLE)


def sfx_volume(cfg: dict) -> float:
    v = cfg.get("sfx_volume")
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return 0.35
    return max(0.0, min(1.0, float(v)))


def voice_mode(cfg: dict) -> str:
    v = cfg.get("voice")
    return v if v in ("off", "away", "always") else "away"


def voice_allowed(cfg: dict, hidden: bool, hour: int, idle_seconds: Optional[float], replies: bool = False) -> bool:
    """config "voice": off | away (default: only when you are not at the keyboard) | always."""
    m = voice_mode(cfg)
    if m == "off" or hidden or quiet(hour):
        return False
    if replies:
        return m == "always"
    return m == "always" or (idle_seconds is not None and idle_seconds > AWAY_IDLE)


_PLAIN_KEEP = set(",.:;'!?-()")


def plain(s: str) -> str:
    """Letters, digits, spaces and light punctuation only (no emoji or symbols read aloud)."""
    kept = "".join(c for c in s if c.isalnum() or c.isspace() or c in _PLAIN_KEEP)
    return re.sub(r"\s+", " ", kept).strip()


class LinePicker:
    """Pick a line from a pool, never the same one twice in a row."""

    def __init__(self, rng: Optional[random.Random] = None):
        self.rng = rng or random.Random()
        self.last: Dict[str, str] = {}

    def pick(self, pool: str, lines: List[str]) -> str:
        choices = [l for l in lines if l != self.last.get(pool)] if len(lines) > 1 else lines
        line = self.rng.choice(choices) if choices else ""
        self.last[pool] = line
        return line


TEST_LINE = "Huzzah! Your jester is here. I shall shout when your prompts finish. Lovingly."


def spoken_line(r: Reminder, sessions: Dict[str, Session], picker: LinePicker) -> Optional[str]:
    """What the jester says out loud for a reminder (None = stay silent). Project names only, never code or prompts."""
    s = sessions.get(r.session_id or "")
    proj = re.sub(r"[-_]", " ", s.project) if s is not None else ""
    p = proj or "your session"
    if r.key.startswith("done:"):
        return picker.pick("done", [
            "Huzzah! %s hath finished, my liege!" % p, "Ta-da! %s is done, and I didn't drop a single ball." % p,
            "Hear ye, hear ye! %s is complete!" % p, "Done and dusted in %s. Applause, please." % p,
            "%s is finished! I'd bow, but my hat would fall off." % p, "Behold! %s is done. Your move, your majesty." % p])
    if r.key.startswith("wait:"):
        return picker.pick("wait", [
            "Psst, my liege! %s awaits your royal nod." % p, "A decree is needed! %s wants your OK." % p,
            "Ahem. %s stands frozen until you say yes." % p, "Your jester begs a moment: %s needs permission." % p])
    if r.key.startswith("idle:"):
        return picker.pick("idle", [
            "%s finished long ago and sits alone. Even jesters get lonely." % p,
            "Psst. %s finished a while back. Shall I juggle until you return?" % p,
            "The court of %s awaits. It finished ages ago." % p])
    if r.key == "break":
        return picker.pick("break", [
            "Fifty minutes of toil! Stretch, sip some water, rest thine eyes.",
            "Even kings take breaks. Stand up, stretch, drink some water."])
    return None
