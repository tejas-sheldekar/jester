"""Pure math for the jester rig: colours, vector helpers, affine transforms, two-bone IK, the pose record,
timelines, and the plain data records (particles, hat tails, limbs, frame items).

Python port of the rig half of the Kotlin JesterRig (itself a port of the macOS Jester.swift). World space is y-up
with the ground at y = 0. Points are plain (x, y) tuples and transforms are (a, b, c, d, tx, ty) tuples with the
CoreGraphics convention x' = a x + c y + tx, y' = b x + d y + ty (the same order cairo.Matrix takes).
No cairo import here, so the state machine and tests stay cheap.
"""

import math
import random

PI = math.pi
_sin = math.sin
_cos = math.cos
_hypot = math.hypot


# MARK: colours (Crimson Nova), (r, g, b, a) floats in 0..1
def rgb(r, g, b, a=1.0):
    return (r / 255.0, g / 255.0, b / 255.0, a)


class JC:
    crimson = rgb(230, 57, 70)
    red = rgb(255, 77, 94)
    rose = rgb(232, 130, 140)
    blush = rgb(242, 167, 160)
    amber = rgb(224, 165, 92)
    ink = rgb(18, 11, 13)
    skin = rgb(253, 233, 221)
    cream = rgb(255, 244, 236)
    gold = rgb(246, 196, 92)
    goldDark = rgb(170, 112, 38)
    crimsonDark = rgb(150, 30, 44)
    amberDark = rgb(176, 116, 50)
    mouth = rgb(96, 16, 26)
    wood = rgb(122, 74, 52)
    white = rgb(255, 255, 255)
    sweat = rgb(150, 205, 255)
    confetti = (crimson, amber, rose, gold, red, blush)


# MARK: math
ZERO = (0.0, 0.0)


def is_finite(*vals):
    for v in vals:
        if not math.isfinite(v):
            return False
    return True


def pt_finite(p):
    return math.isfinite(p[0]) and math.isfinite(p[1])


def add(a, b):
    return (a[0] + b[0], a[1] + b[1])


def sub(a, b):
    return (a[0] - b[0], a[1] - b[1])


def mul(a, s):
    return (a[0] * s, a[1] * s)


def length(p):
    return _hypot(p[0], p[1])


def norm(p):
    l = _hypot(p[0], p[1])
    if l < 1e-6:
        return (0.0, 1.0)
    return (p[0] / l, p[1] / l)


def mixf(a, b, t):
    return a + (b - a) * t


def mixp(a, b, t):
    return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)


def clamp(v, lo=0.0, hi=1.0):
    return hi if v > hi else (lo if v < lo else v)


def smooth(t):
    x = clamp(t)
    return x * x * (3 - 2 * x)


def ease_out(t):
    x = 1 - clamp(t)
    return 1 - x * x * x


def ease_in(t):
    x = clamp(t)
    return x * x * x


def seg(t, a, b):
    """progress of t through [a, b], clamped to 0..1"""
    return clamp((t - a) / (b - a))


def osc(t, hz, ph=0.0):
    return _sin(2 * PI * hz * t + ph)


def fract(x):
    return x - math.floor(x)


def bez(a, c, b, t):
    u = 1 - t
    k0 = u * u
    k1 = 2 * u * t
    k2 = t * t
    return (a[0] * k0 + c[0] * k1 + b[0] * k2, a[1] * k0 + c[1] * k1 + b[1] * k2)


def rnd(a, b):
    return a + random.random() * (b - a)


def kmod(a, b):
    """Kotlin/Swift floating remainder (sign of the dividend), unlike Python's %"""
    return math.fmod(a, b)


# MARK: affine transforms (CGAffineTransform). Builders compose like CG: the new op applies first, in local space.
IDENTITY = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


def TR(p):
    return (1.0, 0.0, 0.0, 1.0, p[0], p[1])


def translated(m, x, y):
    a, b, c, d, tx, ty = m
    return (a, b, c, d, a * x + c * y + tx, b * x + d * y + ty)


def rotated(m, r):
    a, b, c, d, tx, ty = m
    cs = _cos(r)
    sn = _sin(r)
    return (a * cs + c * sn, b * cs + d * sn, c * cs - a * sn, d * cs - b * sn, tx, ty)


def scaled(m, sx, sy):
    a, b, c, d, tx, ty = m
    return (a * sx, b * sx, c * sy, d * sy, tx, ty)


def apply(m, p):
    x, y = p
    return (m[0] * x + m[2] * y + m[4], m[1] * x + m[3] * y + m[5])


def aff_finite(m):
    for v in m:
        if not math.isfinite(v):
            return False
    return True


def ik(root, target, l1, l2, bend):
    """Two-bone IK: returns (joint, end). bend = -1 bends to the left of the root->target line, +1 to the right."""
    dx = target[0] - root[0]
    dy = target[1] - root[1]
    l = _hypot(dx, dy)
    dist = clamp(l, abs(l1 - l2) + 0.01, (l1 + l2) * 0.999)
    cos_a = clamp((l1 * l1 + dist * dist - l2 * l2) / (2 * l1 * dist), -1.0, 1.0)
    ang = math.atan2(dy, dx) + bend * math.acos(cos_a)
    joint = (root[0] + _cos(ang) * l1, root[1] + _sin(ang) * l1)
    if l < 1e-6:
        nx, ny = 0.0, 1.0
    else:
        nx, ny = dx / l, dy / l
    return joint, (root[0] + nx * dist, root[1] + ny * dist)


# MARK: pose
_SCALARS = (
    "rot", "squash", "hipY", "lean", "headTilt", "headNod", "feetAttach", "eyeOpen", "happy", "dizzy", "mouthOpen",
    "smile", "brow", "tongue", "followMouse", "marotte", "marotteAngle", "marotteGrip", "orb", "scroll",
    "writeProgress", "quill", "card", "cardFlip", "balls", "alert", "thought", "sweat", "stars", "glow", "droop")
_POINTS = ("root", "handL", "handR", "footL", "footR", "look", "scrollPos", "ball0", "ball1", "ball2")
_FIELDS = _SCALARS + _POINTS


class JPose:
    """Everything that moves. Hands, props and balls live in torso space (origin = hip, rotated with lean);
    feet live in ground space unless feetAttach pulls them into body space (jumps, flips).
    Field names keep the Kotlin/Swift spelling so the choreography reads 1:1 against the sources."""
    __slots__ = _FIELDS

    def __init__(self):
        self.root = ZERO
        self.rot = 0.0
        self.squash = 1.0
        self.hipY = 44.0
        self.lean = 0.0
        self.headTilt = 0.0
        self.headNod = 0.0
        self.handL = (-19.0, 6.0)
        self.handR = (19.0, 6.0)
        self.footL = (-11.0, 0.0)
        self.footR = (11.0, 0.0)
        self.feetAttach = 0.0
        self.eyeOpen = 1.0
        self.happy = 0.0
        self.dizzy = 0.0
        self.mouthOpen = 0.1
        self.smile = 0.6
        self.brow = 0.0
        self.tongue = 0.0
        self.look = ZERO
        self.followMouse = 0.0
        self.marotte = 0.0
        self.marotteAngle = 0.12
        self.marotteGrip = 0.3
        self.orb = 0.0
        self.scroll = 0.0
        self.scrollPos = (-3.0, 16.0)
        self.writeProgress = 4.0
        self.quill = 0.0
        self.card = 0.0
        self.cardFlip = 0.0
        self.balls = 0.0
        self.ball0 = ZERO
        self.ball1 = ZERO
        self.ball2 = ZERO
        self.alert = 0.0
        self.thought = 0.0
        self.sweat = 0.0
        self.stars = 0.0
        self.glow = 0.45
        self.droop = 0.0

    def copy(self):
        r = JPose.__new__(JPose)
        for k in _FIELDS:
            setattr(r, k, getattr(self, k))
        return r

    def is_finite(self):
        for k in _SCALARS:
            if not math.isfinite(getattr(self, k)):
                return False
        for k in _POINTS:
            if not pt_finite(getattr(self, k)):
                return False
        return True

    @staticmethod
    def mix(a, b, t):
        if t <= 0:
            return a
        if t >= 1:
            return b
        r = JPose.__new__(JPose)
        for k in _SCALARS:
            x = getattr(a, k)
            setattr(r, k, x + (getattr(b, k) - x) * t)
        for k in _POINTS:
            p = getattr(a, k)
            q = getattr(b, k)
            setattr(r, k, (p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t))
        return r


def timeline(t, phases, xf=0.09):
    """Plays phases back to back with a short cross-fade at each boundary so nothing pops.
    phases: sequence of (start, fn(t) -> JPose)."""
    i = 0
    n = len(phases)
    while i + 1 < n and t >= phases[i + 1][0]:
        i += 1
    cur = phases[i][1](t)
    if i == 0 or t - phases[i][0] >= xf:
        return cur
    return JPose.mix(phases[i - 1][1](t), cur, smooth((t - phases[i][0]) / xf))


# MARK: particles
# kinds, in the Kotlin enum order (the ordinal is part of sprite cache keys)
CONFETTI, SPARKLE, ZZZ, NOTE, PUFF, CARD, INK = range(7)
PKIND_NAMES = ("CONFETTI", "SPARKLE", "ZZZ", "NOTE", "PUFF", "CARD", "INK")


class Particle:
    __slots__ = ("kind", "p", "v", "life", "rot", "spin", "size", "color", "age")

    def __init__(self, kind, p, v, life, rot=0.0, spin=0.0, size=1.0, color=JC.white):
        self.kind = kind
        self.p = p
        self.v = v
        self.life = life
        self.rot = rot
        self.spin = spin
        self.size = size
        self.color = color
        self.age = 0.0


class Tail:
    __slots__ = ("l1", "l2", "color", "base", "mid", "tip", "vMid", "vTip", "lastJingle", "ready")

    def __init__(self, l1, l2, color):
        self.l1 = l1
        self.l2 = l2
        self.color = color
        self.base = ZERO
        self.mid = ZERO
        self.tip = ZERO
        self.vMid = ZERO
        self.vTip = ZERO
        self.lastJingle = 0.0
        self.ready = False


class Limb:
    __slots__ = ("a", "j", "b", "color", "w", "l1", "l2")

    def __init__(self, a, j, b, color, w, l1, l2):
        self.a = a
        self.j = j
        self.b = b
        self.color = color
        self.w = w
        self.l1 = l1
        self.l2 = l2


class Item:
    """a transform (local -> world) and an alpha; alpha <= 0.02 means hidden"""
    __slots__ = ("xf", "alpha")

    def __init__(self, xf, alpha):
        self.xf = xf
        self.alpha = alpha


Item.none = Item(IDENTITY, 0.0)


def _item_ok(i):
    return aff_finite(i.xf) and math.isfinite(i.alpha)


class Frame:
    """All transforms + alphas for one frame (what the painter needs)."""
    __slots__ = ("legs", "shoes", "arms", "sleeves", "hands", "tailBells", "squash", "shadow", "marotte", "orb",
                 "swirl", "scroll", "quill", "card", "cardFront", "balls", "dots", "stars", "alert", "sweat")

    def __init__(self):
        self.legs = []
        self.shoes = []
        self.arms = []
        self.sleeves = []
        self.hands = []
        self.tailBells = []
        self.squash = IDENTITY
        self.shadow = Item.none
        self.marotte = Item.none
        self.orb = Item.none
        self.swirl = Item.none
        self.scroll = Item.none
        self.quill = Item.none
        self.card = Item.none
        self.cardFront = True
        self.balls = []
        self.dots = []
        self.stars = []
        self.alert = Item.none
        self.sweat = Item.none

    def is_finite(self):
        for i in (self.shadow, self.marotte, self.orb, self.swirl, self.scroll, self.quill, self.card, self.alert,
                  self.sweat):
            if not _item_ok(i):
                return False
        for lst in (self.balls, self.dots, self.stars):
            for i in lst:
                if not _item_ok(i):
                    return False
        for lst in (self.shoes, self.sleeves, self.hands, self.tailBells):
            for m in lst:
                if not aff_finite(m):
                    return False
        if not aff_finite(self.squash):
            return False
        for lst in (self.legs, self.arms):
            for l in lst:
                if not (pt_finite(l.a) and pt_finite(l.j) and pt_finite(l.b)):
                    return False
        return True
