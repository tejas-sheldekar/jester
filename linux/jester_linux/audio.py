"""Procedural sound effects, babble and spoken lines (port of mac/app/JesterAudio.swift and the Mac Voice class).

Everything is synthesised in Python (no audio files): mono 16-bit PCM, piped to `pw-play` (or `aplay`).
Synthesis is slow in pure Python, so it runs lazily on a worker thread and each effect is cached after its first
use. Nothing here blocks the GTK main loop. Speech goes through `spd-say` (speech-dispatcher, local only).
"""
from __future__ import annotations

import math
import queue
import random
import shutil
import subprocess
import threading
import time
from array import array
from typing import Callable, Dict, List, Optional, Tuple

SR = 44100
EFFECTS = ("jingle", "tinkle", "boing", "whoosh", "slide", "thud", "tada", "flick", "giggle")
MAX_PLAYERS = 4


# ---------------------------------------------------------------------- synthesis (pure)
def n(secs: float) -> int:
    return int(secs * SR)


def peak(s: List[float], target: float) -> List[float]:
    m = max((abs(v) for v in s), default=0.0)
    return [v * target / m for v in s] if m > 0 else s


def bell(f: float, dur: float, gain: float) -> List[float]:
    partials = ((1, 1, 7), (2.76, 0.5, 10), (5.4, 0.25, 15), (8.93, 0.12, 22))
    out = []
    tau = 2 * math.pi
    for i in range(n(dur)):
        t = i / SR
        atk = min(1.0, t / 0.002)
        v = 0.0
        for mul, amp, dec in partials:
            v += amp * math.exp(-t * dec) * math.sin(tau * f * mul * t)
        out.append(atk * v * gain * 0.45)
    return out


def mix(parts: List[Tuple[float, List[float]]]) -> List[float]:
    length = max((n(at) + len(s) for at, s in parts), default=0)
    out = [0.0] * length
    for at, s in parts:
        o = n(at)
        for i, v in enumerate(s):
            out[o + i] += v
    return out


def jingle(count: int, spread: float, gain: float, rng: random.Random) -> List[float]:
    return mix([(k * spread / max(1, count - 1) + rng.uniform(0, 0.015), bell(rng.uniform(2300, 3600), 0.45, gain))
                for k in range(count)])


def boing() -> List[float]:
    ph, out = 0.0, []
    for i in range(n(0.6)):
        t = i / SR
        f = (110 + 320 * math.exp(-7 * t)) * (1 + 0.18 * math.sin(2 * math.pi * 26 * t) * math.exp(-3 * t))
        ph += 2 * math.pi * f / SR
        out.append(math.sin(ph) * math.exp(-3.2 * t) * min(1.0, t / 0.004) * 0.7)
    return out


def whoosh(d: float, rng: random.Random) -> List[float]:
    lp, out = 0.0, []
    for i in range(n(d)):
        u = (i / SR) / d
        a = 0.02 + 0.25 * math.sin(math.pi * u)      # low-pass cutoff sweeps up then down
        lp += a * (rng.uniform(-1, 1) - lp)
        out.append(lp * math.sin(math.pi * u) * 1.6)
    return out


def slide() -> List[float]:
    ph, out = 0.0, []
    for i in range(n(0.6)):
        t = i / SR
        u = t / 0.6
        f = (1600 - 1250 * u * u) * (1 + 0.012 * math.sin(2 * math.pi * 7 * t))
        ph += 2 * math.pi * f / SR
        out.append((math.sin(ph) + 0.2 * math.sin(2 * ph)) * min(1.0, t / 0.02) * (1 - u * 0.6) * 0.45)
    return out


def thud(rng: random.Random) -> List[float]:
    ph, lp, out = 0.0, 0.0, []
    for i in range(n(0.35)):
        t = i / SR
        ph += 2 * math.pi * (95 - 50 * t) / SR
        lp += 0.08 * (rng.uniform(-1, 1) - lp)
        out.append((math.sin(ph) * math.exp(-9 * t) * 0.9 + lp * math.exp(-25 * t) * 1.4) * min(1.0, t / 0.002))
    return out


def tada(rng: random.Random) -> List[float]:
    notes = (1046.5, 1318.5, 1568.0, 2093.0)   # C6 E6 G6 C7
    return mix([(k * 0.06, bell(f, 0.9, 0.55)) for k, f in enumerate(notes)]
               + [(0.24, jingle(4, 0.1, 0.3, rng))])


def flick(rng: random.Random) -> List[float]:
    ph, out = 0.0, []
    for i in range(n(0.06)):
        t = i / SR
        ph += 2 * math.pi * (900 + 18000 * t) / SR
        out.append(math.sin(ph) * math.exp(-40 * t) * 0.5)
    return out + [v * 0.5 for v in whoosh(0.18, rng)]


def formant(f0: float, f1: float, f2: float, dur: float, drop: float) -> List[float]:
    """Voiced vowel: harmonics of f0 weighted by two formant peaks; pitch falls by `drop` over the syllable."""
    count = n(dur)
    nh = max(1, int(5000 / f0))
    amps = []
    for k in range(1, nh + 1):
        f = k * f0
        amps.append(1 / (1 + ((f - f1) / 90) ** 2) + 0.6 / (1 + ((f - f2) / 220) ** 2) + 0.04)
    phase, out = 0.0, []
    for i in range(count):
        t = i / SR
        u = t / dur
        phase += 2 * math.pi * f0 * (1 - drop * u) * (1 + 0.01 * math.sin(2 * math.pi * 6 * t)) / SR
        s = 0.0
        for k, a in enumerate(amps):
            s += a * math.sin((k + 1) * phase)
        env = min(1.0, t / 0.006) * min(1.0, (dur - t) / 0.025)
        out.append(s * env * 0.16)
    return out


def giggle() -> List[float]:
    out: List[float] = []
    for k, f0 in enumerate((720.0, 700.0, 660.0, 610.0)):
        out += formant(f0, 300, 2300, 0.13 if k == 3 else 0.085, 0.12)
        out += [0.0] * n(0.055)
    return out


def fnv1a(text: str) -> int:
    h = 14695981039346656037
    for b in text.encode("utf-8"):
        h = ((h ^ b) * 1099511628211) & 0xFFFFFFFFFFFFFFFF
    return h


class SplitMix64:
    """Deterministic PRNG so a babble line always sounds the same (same as the Mac)."""

    def __init__(self, seed: int):
        self.s = seed & 0xFFFFFFFFFFFFFFFF

    def next(self) -> int:
        M = 0xFFFFFFFFFFFFFFFF
        self.s = (self.s + 0x9E3779B97F4A7C15) & M
        z = self.s
        z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & M
        z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & M
        return z ^ (z >> 31)


def babble_samples(text: str) -> Optional[List[float]]:
    letters = sum(1 for c in text if c.isalpha())
    if letters == 0:
        return None
    rng = SplitMix64(fnv1a(text))
    vowels = ((730, 1090), (530, 1840), (300, 2290), (570, 840), (440, 1020))
    out: List[float] = []
    for i in range(min(22, max(3, letters // 3))):
        v = vowels[rng.next() % len(vowels)]
        f0 = 420 + (rng.next() % 160) - (60 if i % 5 == 4 else 0)
        out += formant(f0, v[0], v[1], 0.07, 0.06)
        out += [0.0] * n(0.022)
    return peak(out, 0.4)


def effect(name: str, rng: Optional[random.Random] = None) -> Optional[List[float]]:
    rng = rng or random.Random()
    if name == "jingle":
        return peak(jingle(5, 0.14, 0.5, rng), 0.6)
    if name == "tinkle":
        return peak(jingle(2, 0.05, 0.25, rng), 0.3)
    if name == "boing":
        return peak(boing(), 0.6)
    if name == "whoosh":
        return peak(whoosh(0.42, rng), 0.55)
    if name == "slide":
        return peak(slide(), 0.45)
    if name == "thud":
        return peak(thud(rng), 0.7)
    if name == "tada":
        return peak(tada(rng), 0.6)
    if name == "flick":
        return peak(flick(rng), 0.45)
    if name == "giggle":
        return peak(giggle(), 0.5)
    return None


def to_pcm16(samples: List[float], gain: float) -> bytes:
    a = array("h", (int(max(-1.0, min(1.0, v * gain)) * 32767) for v in samples))
    if array("h", [1]).tobytes()[0] == 0:     # big-endian host: PCM is little-endian
        a.byteswap()
    return a.tobytes()


def player_command() -> Optional[List[str]]:
    if shutil.which("pw-play"):
        return ["pw-play", "-a", "--rate", str(SR), "--channels", "1", "--format", "s16",
                "--media-role", "Notification", "-"]
    if shutil.which("aplay"):
        return ["aplay", "-q", "-t", "raw", "-f", "S16_LE", "-r", str(SR), "-c", "1", "-"]
    return None


# ---------------------------------------------------------------------- playback
class Audio:
    """Non-blocking effect player. play() and babble() return at once; a worker synthesises and pipes."""

    def __init__(self, command: Optional[List[str]] = None, log: Callable[[str], None] = lambda m: None):
        self.volume = 0.35
        self.command = command if command is not None else player_command()
        self.log = log
        self.cache: Dict[str, List[float]] = {}
        self.last_played: Dict[str, float] = {}
        self.procs: List[subprocess.Popen] = []
        self.q: "queue.Queue" = queue.Queue(maxsize=16)
        self.thread: Optional[threading.Thread] = None
        self.rng = random.Random()

    def _start(self):
        if self.thread is None:
            self.thread = threading.Thread(target=self._worker, name="jester-audio", daemon=True)
            self.thread.start()

    def play(self, name: str, gain: float = 1.0, min_gap: float = 0.12) -> bool:
        """min_gap stops the same sound machine-gunning (bells on every swing of the hat)."""
        if name not in EFFECTS or not self.command:
            return False
        now = time.monotonic()
        last = self.last_played.get(name)
        if last is not None and now - last < min_gap:
            return False
        self.last_played[name] = now
        return self._put(("fx", name, gain * self.volume))

    def babble(self, text: str) -> bool:
        if not self.command or not text:
            return False
        return self._put(("babble", text, self.volume))

    def warm(self, names=EFFECTS) -> None:
        """Synthesise effects ahead of time (on the worker) so the first play is instant."""
        for nm in names:
            self._put(("warm", nm, 0.0))

    def _put(self, job) -> bool:
        self._start()
        try:
            self.q.put_nowait(job)
            return True
        except queue.Full:
            return False

    def _worker(self):
        while True:
            kind, arg, gain = self.q.get()
            try:
                if kind == "warm":
                    if arg not in self.cache:
                        self.cache[arg] = effect(arg, self.rng) or []
                    continue
                if kind == "fx":
                    if arg not in self.cache:
                        self.cache[arg] = effect(arg, self.rng) or []
                    samples = self.cache[arg]
                else:
                    samples = babble_samples(arg) or []
                if samples and gain > 0:
                    self._spawn(to_pcm16(samples, gain))
            except Exception as e:   # never let a sound kill the worker
                self.log("audio: %r" % e)

    def _spawn(self, pcm: bytes):
        self.procs = [p for p in self.procs if p.poll() is None]
        if len(self.procs) >= MAX_PLAYERS:
            return
        try:
            p = subprocess.Popen(self.command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, start_new_session=True)
        except OSError as e:
            self.log("audio: cannot start %s: %s" % (self.command[0], e))
            self.command = None
            return
        self.procs.append(p)
        # feed and close stdin from a short-lived thread: a 1 s clip is ~88 KB, more than a pipe buffer
        threading.Thread(target=self._feed, args=(p, pcm), daemon=True).start()

    @staticmethod
    def _feed(p: subprocess.Popen, pcm: bytes):
        try:
            p.stdin.write(pcm)
            p.stdin.close()
        except (BrokenPipeError, OSError, ValueError):
            pass
        try:
            p.wait(timeout=30)
        except subprocess.TimeoutExpired:
            p.kill()

    def stop(self):
        for p in self.procs:
            if p.poll() is None:
                try:
                    p.terminate()
                except OSError:
                    pass
        self.procs = []


# ---------------------------------------------------------------------- voice
class Voice:
    """Spoken lines through spd-say. config "voice_name" picks a synthesis voice (spd-say -y)."""

    def __init__(self, log: Callable[[str], None] = lambda m: None):
        self.log = log
        self.available = shutil.which("spd-say") is not None
        self.last_spoken: Dict[str, float] = {}
        self.speaking_until = 0.0
        self.voice_name = ""

    def speak(self, text: str, key: str, min_gap: float = 20.0, clock=time.monotonic) -> bool:
        now = clock()
        last = self.last_spoken.get(key)
        if last is not None and now - last < min_gap:
            return False
        self.last_spoken[key] = now
        if not self.available or not text:
            return False
        cmd = ["spd-say", "-l", "en", "-r", "8", "-p", "30"]
        if self.voice_name:
            cmd += ["-y", self.voice_name]
        cmd += ["--", text]
        # a rough guess at speaking time, so babble does not talk over the voice
        self.speaking_until = now + 0.35 + 0.4 * len(text.split())
        threading.Thread(target=self._run, args=(cmd,), daemon=True).start()
        return True

    def _run(self, cmd):
        time.sleep(0.35)    # let the bell land first
        try:
            subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           timeout=10)
        except (OSError, subprocess.SubprocessError) as e:
            self.log("voice: %s" % e)

    def is_speaking(self, clock=time.monotonic) -> bool:
        return clock() < self.speaking_until
