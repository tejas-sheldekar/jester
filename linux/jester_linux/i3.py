"""i3 / X11 window knowledge: which window hosts a Claude Code session, and focusing it.

Resolution (done here, never in the hook):
  1. the session's `window_id` ($WINDOWID of the terminal) if that window is in the i3 tree
  2. else each pid in `ancestors` (nearest first) -> `xdotool search --pid` (cached), keeping windows in the tree;
     when one pid owns several windows (single-process terminals), prefer the window that was focused when the
     user last submitted a prompt in that session (a hint the app learns), then one whose title names the project
  3. else that focus hint alone, if the window still exists
Focus: `i3-msg '[id=<wid>] focus'` (switches workspace when needed), then optionally park the pointer in the
window so focus-follows-mouse does not hand focus back to whatever lies under the mascot.

Nothing in here may run on the GTK main loop except the pure parsers: callers use a worker thread.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from typing import Callable, Dict, Iterable, List, Optional

LOCKERS = ("i3lock", "xsecurelock", "slock", "xtrlock", "physlock", "xscreensaver-gfx")


class Win:
    __slots__ = ("wid", "name", "cls", "workspace", "rect", "focused")

    def __init__(self, wid: int, name: str, cls: str, workspace: str, rect: tuple, focused: bool):
        self.wid, self.name, self.cls, self.workspace, self.rect, self.focused = wid, name, cls, workspace, rect, focused

    def __repr__(self):
        return "Win(%d ws%s %r)" % (self.wid, self.workspace, self.name)


def run(cmd: List[str], timeout: float = 2.0) -> Optional[str]:
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return None
    if r.returncode != 0:
        return None
    return r.stdout.decode("utf-8", "replace")


def parse_tree(tree: dict) -> Dict[int, Win]:
    """All X client windows in an i3 tree (`i3-msg -t get_tree`), keyed by X window id."""
    out: Dict[int, Win] = {}

    def walk(node, ws):
        if not isinstance(node, dict):
            return
        if node.get("type") == "workspace":
            ws = str(node.get("name") or "")
        wid = node.get("window")
        if isinstance(wid, int) and wid > 0:
            props = node.get("window_properties") or {}
            r = node.get("rect") or {}
            rect = (int(r.get("x", 0)), int(r.get("y", 0)), int(r.get("width", 0)), int(r.get("height", 0)))
            out[wid] = Win(wid, str(node.get("name") or ""), str(props.get("class") or ""), ws, rect,
                           bool(node.get("focused")))
        for c in (node.get("nodes") or []) + (node.get("floating_nodes") or []):
            walk(c, ws)

    walk(tree, "")
    return out


def get_tree() -> Optional[Dict[int, Win]]:
    txt = run(["i3-msg", "-t", "get_tree"])
    if txt is None:
        return None
    try:
        return parse_tree(json.loads(txt))
    except ValueError:
        return None


def search_pid(pid: int) -> List[int]:
    """X windows whose _NET_WM_PID is pid (may include unmapped helper windows)."""
    txt = run(["xdotool", "search", "--pid", str(int(pid))], timeout=1.5)
    if not txt:
        return []
    out = []
    for line in txt.split():
        try:
            out.append(int(line))
        except ValueError:
            pass
    return out


class Resolver:
    """Session (dict from the hook) -> X window id in the i3 tree, with a pid -> windows cache."""

    def __init__(self, search: Callable[[int], List[int]] = search_pid, ttl: float = 20.0,
                 clock: Callable[[], float] = time.monotonic):
        self.search, self.ttl, self.clock = search, ttl, clock
        self.cache: Dict[int, tuple] = {}

    def windows_for_pid(self, pid: int) -> List[int]:
        now = self.clock()
        hit = self.cache.get(pid)
        if hit is not None and now - hit[0] < self.ttl:
            return hit[1]
        wins = self.search(pid)
        self.cache[pid] = (now, wins)
        if len(self.cache) > 512:
            for k in sorted(self.cache, key=lambda k: self.cache[k][0])[:256]:
                del self.cache[k]
        return wins

    def resolve(self, raw: dict, tree: Dict[int, Win], hint: int = 0) -> int:
        return self.resolve_ex(raw, tree, hint)[0]

    def resolve_ex(self, raw: dict, tree: Dict[int, Win], hint: int = 0):
        """(window id or 0, sure). `sure` is False for a guess: the pid owns several windows and nothing picked one.
        A guess is fine for a click-to-focus, but must not decide "the user is looking at this session" (that would
        swallow nudges for every session sharing the terminal process).

        hint: the window that had focus when the user last submitted a prompt in this session (learned by the
        app). It settles which window it is when one process owns several (VTE, Terminator, kitty, WezTerm), and
        stands in when the pid chain leads to no window at all (tmux / screen servers)."""
        wid = raw.get("window_id")
        if isinstance(wid, int) and not isinstance(wid, bool) and wid in tree:
            return wid, True
        project = raw.get("project") if isinstance(raw.get("project"), str) else ""
        anc = raw.get("ancestors")
        for pid in (anc if isinstance(anc, list) else []):
            if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 1:
                continue
            cands = [w for w in self.windows_for_pid(pid) if w in tree]
            if not cands:
                continue
            if hint in cands:
                return hint, True
            if len(cands) == 1:
                return cands[0], True
            if project:
                named = [w for w in cands if project in tree[w].name]
                if len(named) == 1:
                    return named[0], True
            return cands[0], False
        return (hint, True) if hint and hint in tree else (0, False)


def focus_command(wid: int) -> List[str]:
    return ["i3-msg", "[id=%d] focus" % int(wid)]


def warp_command(wid: int, rect: tuple) -> List[str]:
    _, _, w, h = rect
    return ["xdotool", "mousemove", "--window", str(int(wid)), str(max(1, w // 2)), str(max(1, h // 2))]


def focus(wid: int, tree: Optional[Dict[int, Win]] = None, warp: bool = True) -> bool:
    """Focus an X window through i3 (blocking; call from a worker thread)."""
    if wid <= 0:
        return False
    out = run(focus_command(wid))
    ok = out is not None and '"success":true' in out.replace(" ", "")
    if ok and warp:
        win = (tree or {}).get(wid)
        if win is not None and win.rect[2] > 0:
            run(warp_command(wid, win.rect), timeout=1.0)
    return ok


# ---------------------------------------------------------------------- screen lock
def parse_locked_hint(out: str) -> bool:
    return any(line.strip().lower() in ("lockedhint=yes", "yes") for line in out.splitlines())


def screen_locked() -> bool:
    """True if logind says the session is locked, or a known X screen locker runs for this user."""
    sid = os.environ.get("XDG_SESSION_ID")
    if sid and shutil.which("loginctl"):
        out = run(["loginctl", "show-session", sid, "-p", "LockedHint"], timeout=1.0)
        if out and parse_locked_hint(out):
            return True
    if shutil.which("pgrep"):
        try:
            r = subprocess.run(["pgrep", "-u", str(os.getuid()), "-x", "|".join(LOCKERS)], capture_output=True,
                               timeout=1.0, stdin=subprocess.DEVNULL)
            return r.returncode == 0
        except (OSError, subprocess.SubprocessError):
            pass
    return False


def available() -> bool:
    return shutil.which("i3-msg") is not None


def sessions_in_window(resolved: Dict[str, int], wid: int) -> Iterable[str]:
    return [sid for sid, w in resolved.items() if w and w == wid]
