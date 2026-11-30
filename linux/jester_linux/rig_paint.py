"""cairo renderer for JesterRig (port of the Kotlin JesterPainter / Swift CG renderer).

Two paths, like the Kotlin painter:
  * vector (use_sprites = False): every part stroked/filled each frame; the reference output.
  * sprites (default): every rigid part is rasterised once into a cairo.ImageSurface at zoom * 1.5 and each frame is
    only a matrix + paint per part. The face features and the scroll text are re-baked only when they change; the
    three hat tails stay vector. Changing rig.zoom drops every baked sprite.

All drawing happens in rig world space (y-up, ground at y = 0); JesterRig.draw() sets up the flip.
"""

import math

import cairo

from .rig_core import (
    JC, rgb, CONFETTI, SPARKLE, ZZZ, NOTE, PUFF, CARD, INK, clamp,
)

PI = math.pi
TWO_PI = 2 * math.pi
_sin = math.sin
_cos = math.cos

_WHITE18 = rgb(255, 255, 255, 0.18)
_BLACK = rgb(0, 0, 0)
_BELL_HI = rgb(255, 245, 210, 0.9)
_FACE_SHADE = rgb(225, 150, 140, 0.25)
_CHEEK = rgb(232, 130, 140, 0.55)
_NOSE_HI = rgb(255, 255, 255, 0.7)
_ORB_HI = rgb(255, 255, 255, 0.85)
_SWIRL = rgb(255, 240, 200, 0.7)
_SCRIPT = rgb(60, 30, 40, 0.8)
_BALL_HI = rgb(255, 255, 255, 0.6)
_BALL_COLS = (JC.crimson, JC.amber, JC.red)
_CAP_XS = (-11.0, 0.0, 11.0)
_FILTER = cairo.FILTER_BILINEAR


class _Sprite:
    __slots__ = ("surf", "pat", "L")

    def __init__(self, surf, min_x, max_y, inv):
        self.surf = surf
        self.pat = cairo.SurfacePattern(surf)
        self.pat.set_filter(_FILTER)
        # sprite pixels -> sprite-local (y-up) space
        self.L = cairo.Matrix(inv, 0.0, 0.0, -inv, min_x, max_y)


class JesterPainter:
    def __init__(self):
        self.use_sprites = True
        self.c = None
        self.ga = 1.0  # global alpha (CGContext.setAlpha)
        self.bake_count = 0  # debug: sprites rasterised so far
        self._slots = [None] * 24
        self._keyed = {}
        self._bake_scale = 0.0
        self._feat_last = [None] * 9
        self._scroll_last = -1
        self._glow_baked = None
        self._cur = None  # world -> device matrix while putting sprites

    # MARK: colour / path helpers (CG-style rects: x, y, w, h)
    def col(self, color):
        self.c.set_source_rgba(color[0], color[1], color[2], color[3] * self.ga)

    def oval_path(self, x, y, w, h):
        c = self.c
        c.new_path()
        c.save()
        c.translate(x + w / 2.0, y + h / 2.0)
        c.scale(w / 2.0, h / 2.0)
        c.arc(0.0, 0.0, 1.0, 0.0, TWO_PI)
        c.close_path()
        c.restore()

    def rrect_path(self, x, y, w, h, r):
        c = self.c
        r = min(r, w / 2.0, h / 2.0)
        c.new_path()
        c.arc(x + w - r, y + r, r, -PI / 2, 0.0)
        c.arc(x + w - r, y + h - r, r, 0.0, PI / 2)
        c.arc(x + r, y + h - r, r, PI / 2, PI)
        c.arc(x + r, y + r, r, PI, 1.5 * PI)
        c.close_path()

    def fill_oval(self, x, y, w, h, color):
        self.oval_path(x, y, w, h)
        self.col(color)
        self.c.fill()

    def fill_rect(self, x, y, w, h, color):
        c = self.c
        c.new_path()
        c.rectangle(x, y, w, h)
        self.col(color)
        c.fill()

    def stroke_path(self, color, w):
        self.col(color)
        self.c.set_line_width(w)
        self.c.stroke()

    def outlined(self, fill, line=2.1):
        """fill the current path, then stroke it in ink (consumes the path)"""
        c = self.c
        self.col(fill)
        c.fill_preserve()
        self.col(JC.ink)
        c.set_line_width(line)
        c.stroke()

    def outlined_oval(self, x, y, w, h, fill, line):
        self.oval_path(x, y, w, h)
        self.outlined(fill, line)

    def outlined_rrect(self, x, y, w, h, r, fill, line):
        self.rrect_path(x, y, w, h, r)
        self.outlined(fill, line)

    def line(self, ax, ay, bx, by, color, w):
        c = self.c
        c.new_path()
        c.move_to(ax, ay)
        c.line_to(bx, by)
        self.stroke_path(color, w)

    def quad(self, cx, cy, x, y):
        c = self.c
        x0, y0 = c.get_current_point()
        c.curve_to(x0 + 2.0 / 3.0 * (cx - x0), y0 + 2.0 / 3.0 * (cy - y0),
                   x + 2.0 / 3.0 * (cx - x), y + 2.0 / 3.0 * (cy - y), x, y)

    def diamond(self, cx, cy, rx, ry):
        c = self.c
        c.move_to(cx, cy + ry)
        c.line_to(cx + rx, cy)
        c.line_to(cx, cy - ry)
        c.line_to(cx - rx, cy)
        c.close_path()

    @staticmethod
    def _style(c):
        c.set_line_join(cairo.LINE_JOIN_ROUND)
        c.set_line_cap(cairo.LINE_CAP_ROUND)

    def _at(self, item, fn):
        if item.alpha <= 0.02:
            return
        c = self.c
        c.save()
        c.transform(cairo.Matrix(*item.xf))
        self.ga = item.alpha if item.alpha < 1 else 1.0
        fn()
        self.ga = 1.0
        c.restore()

    def _at_xf(self, xf, fn):
        c = self.c
        c.save()
        c.transform(cairo.Matrix(*xf))
        fn()
        c.restore()

    # MARK: entry
    def draw(self, rig, cr):
        self._style(cr)
        if self.use_sprites:
            self._draw_sprites(rig, cr)
        else:
            self._draw_vector(rig, cr)

    def _glow_gradient(self, accent, alpha):
        g = cairo.RadialGradient(0.0, 0.0, 0.0, 0.0, 0.0, 95.0)
        g.add_color_stop_rgba(0.0, accent[0], accent[1], accent[2], 0.32 * alpha)
        g.add_color_stop_rgba(1.0, accent[0], accent[1], accent[2], 0.0)
        return g

    def _draw_vector(self, rig, cr):
        self.c = cr
        self.ga = 1.0
        f = rig.frame()
        pose = rig.pose
        c = cr
        # glow (the Mac app draws this as a GPU gradient layer)
        if rig.glow_alpha > 0.01:
            c.save()
            c.translate(rig.glow_center[0], rig.glow_center[1])
            c.new_path()
            c.arc(0.0, 0.0, 95.0, 0.0, TWO_PI)
            c.set_source(self._glow_gradient(rig.accent, rig.glow_alpha))
            c.fill()
            c.restore()
        self._at(f.shadow, self.shadow_local)
        c.save()
        c.transform(cairo.Matrix(*f.squash))
        for i, t in enumerate(rig.tails):
            if not t.ready:
                continue
            self.tail_path(t)
            self.outlined(t.color, 1.9)
            self._at_xf(f.tailBells[i], lambda: self.bell(0.0, 0.0, 4.2, 0.0))
        for i, l in enumerate(f.legs):
            self.limb(l)
            self._at_xf(f.shoes[i], self.shoe_local)
        self._at_xf(rig.Tt, self.torso_local)
        for l in f.arms:
            self.limb(l)
        for i, x in enumerate(f.sleeves):
            colr = f.arms[i].color
            self._at_xf(x, lambda: self.sleeve_local(colr))
        self._at_xf(rig.Tt, self.ruff_local)

        def head():
            self.head_base_local()
            self.features_local(rig)
            self.cap_local()
        self._at_xf(rig.Th, head)
        self._at(f.marotte, self.marotte_local)
        self._at(f.orb, self.orb_local)
        self._at(f.swirl, self.swirl_local)
        self._at(f.scroll, lambda: self.scroll_local(pose.writeProgress))
        self._at(f.quill, self.quill_local)
        self._at(f.card, lambda: self.card_local(f.cardFront))
        for i, b in enumerate(f.balls):
            self._at(b, lambda: self.ball_local(_BALL_COLS[i]))
        for h in f.hands:
            self._at_xf(h, self.hand_local)
        self._at(f.alert, self.alert_local)
        for d in f.dots:
            self._at(d, self.dot_local)
        self._at(f.sweat, self.sweat_local)
        for s in f.stars:
            self._at(s, lambda: self.star(0.0, 0.0, 4.2, 0.0, JC.gold, 5))
        c.restore()
        for q in rig.particles:
            it, front = rig.particle_item(q)
            self._at(it, lambda: self.particle_local(q.kind, q.color, front))

    # MARK: sprites
    def _ensure_scale(self, zoom):
        s = zoom * 1.5
        if s == self._bake_scale:
            return
        self._bake_scale = s
        self._slots = [None] * 24
        self._keyed = {}
        self._feat_last = [None] * 9
        self._scroll_last = -1
        self._glow_baked = None

    def _bake(self, x0, y0, x1, y1, k, fn):
        s = self._bake_scale * k
        w = max(1, int(math.ceil((x1 - x0) * s)))
        h = max(1, int(math.ceil((y1 - y0) * s)))
        self.bake_count += 1
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
        bc = cairo.Context(surf)
        bc.translate(-x0 * s, y1 * s)
        bc.scale(s, -s)
        self._style(bc)
        saved = self.c
        self.c = bc
        self.ga = 1.0
        fn()
        self.c = saved
        self.ga = 1.0
        surf.flush()
        return _Sprite(surf, x0, y1, 1.0 / s)

    def _slot(self, i, x0, y0, x1, y1, fn, k=1.0):
        sp = self._slots[i]
        if sp is None:
            sp = self._bake(x0, y0, x1, y1, k, fn)
            self._slots[i] = sp
        return sp

    def _keyed_sprite(self, key, x0, y0, x1, y1, fn, k=1.0):
        sp = self._keyed.get(key)
        if sp is None:
            sp = self._bake(x0, y0, x1, y1, k, fn)
            self._keyed[key] = sp
        return sp

    def _put_m(self, sp, m, alpha):
        c = self.c
        c.set_matrix(sp.L.multiply(m).multiply(self._cur))
        c.set_source(sp.pat)
        if alpha >= 1.0:
            c.paint()
        else:
            c.paint_with_alpha(alpha)

    def _put(self, sp, xf, alpha=1.0):
        self._put_m(sp, cairo.Matrix(*xf), alpha)

    def _put_item(self, sp, it):
        if it.alpha > 0.02:
            self._put_m(sp, cairo.Matrix(*it.xf), it.alpha if it.alpha < 1 else 1.0)

    def _bone(self, a, b, sp):
        dx = b[0] - a[0]
        dy = b[1] - a[1]
        l = max(1e-6, math.hypot(dx, dy))
        cs = dx / l
        sn = dy / l
        self._put_m(sp, cairo.Matrix(cs, sn, -sn, cs, a[0], a[1]), 1.0)

    def _limb_sprite(self, l, ln, ink):
        key = ("limb", ink, l.color, l.w, ln)
        sp = self._keyed.get(key)
        if sp is not None:
            return sp
        w = l.w + 4.2 if ink else l.w
        h = w / 2 + 1.5

        def fn():
            if ink:
                self.line(0.0, 0.0, ln, 0.0, JC.ink, w)
            else:
                self.line(0.0, 0.0, ln, 0.0, l.color, l.w)
                self.line(0.0, 0.0, ln, 0.0, _WHITE18, l.w * 0.3)
        return self._keyed_sprite(key, -h, -h, ln + h, h, fn)

    def _draw_limb(self, l):
        """ink pass for both bones, then colour pass for both, so the joint shows no seam"""
        self._bone(l.a, l.j, self._limb_sprite(l, l.l1, True))
        self._bone(l.j, l.b, self._limb_sprite(l, l.l2, True))
        self._bone(l.a, l.j, self._limb_sprite(l, l.l1, False))
        self._bone(l.j, l.b, self._limb_sprite(l, l.l2, False))

    def _particle_sprite(self, kind, color, front):
        if kind == CARD:
            return self._card_sprite(front)
        key = ("p", kind, color)
        sp = self._keyed.get(key)
        if sp is not None:
            return sp

        def fn():
            self.particle_local(kind, color, True)
        if kind == CONFETTI:
            return self._keyed_sprite(key, -1.0, -1.0, 1.0, 1.0, fn, 8.0)
        if kind == SPARKLE:
            return self._keyed_sprite(key, -8.0, -8.0, 8.0, 8.0, fn, 1.5)
        if kind == PUFF:
            return self._keyed_sprite(key, -9.0, -9.0, 9.0, 9.0, fn, 2.0)
        if kind == INK:
            return self._keyed_sprite(key, -4.0, -4.0, 4.0, 4.0, fn, 3.0)
        return self._keyed_sprite(key, -5.0, -7.0, 18.0, 18.0, fn, 1.5)

    def _card_sprite(self, front):
        return self._slot(14 if front else 15, -8.0, -10.0, 8.0, 10.0, lambda: self.card_local(front), 1.5)

    def _draw_sprites(self, rig, cr):
        self._ensure_scale(rig.zoom)
        self.c = cr
        self.ga = 1.0
        f = rig.frame()
        pose = rig.pose
        slots = self._slots
        cr.save()
        world = cr.get_matrix()
        self._cur = world
        if rig.glow_alpha > 0.01:
            if slots[0] is None or self._glow_baked != rig.accent:
                self._glow_baked = rig.accent
                acc = rig.accent

                def glow():
                    c = self.c
                    c.new_path()
                    c.arc(0.0, 0.0, 95.0, 0.0, TWO_PI)
                    c.set_source(self._glow_gradient(acc, 1.0))
                    c.fill()
                slots[0] = None
                self._slot(0, -96.0, -96.0, 96.0, 96.0, glow, 0.4)
            gc = rig.glow_center
            self._put(slots[0], (1.0, 0.0, 0.0, 1.0, gc[0], gc[1]), rig.glow_alpha)
        self._put_item(self._slot(1, -28.0, -5.0, 28.0, 5.0, self.shadow_local), f.shadow)
        body = cairo.Matrix(*f.squash).multiply(world)
        self._cur = body
        bell_sp = self._slot(2, -8.0, -8.0, 8.0, 8.0, lambda: self.bell(0.0, 0.0, 4.2, 0.0), 1.5)
        for i, t in enumerate(rig.tails):
            if not t.ready:
                continue
            cr.set_matrix(body)
            self.tail_path(t)
            self.outlined(t.color, 1.9)
            self._put(bell_sp, f.tailBells[i])
        shoe_sp = self._slot(3, -22.0, -3.0, 9.0, 13.0, self.shoe_local, 1.5)
        for i, l in enumerate(f.legs):
            self._draw_limb(l)
            self._put(shoe_sp, f.shoes[i])
        self._put(self._slot(4, -27.0, -17.0, 27.0, 40.0, self.torso_local), rig.Tt)
        for l in f.arms:
            self._draw_limb(l)
        for i, x in enumerate(f.sleeves):
            cl = f.arms[i].color
            self._put(self._slot(5 if cl == JC.crimson else 6, -8.0, -8.0, 8.0, 8.0,
                                 lambda: self.sleeve_local(cl), 1.5), x)
        self._put(self._slot(7, -22.0, 25.0, 22.0, 44.0, self.ruff_local), rig.Tt)
        self._put(self._slot(8, -20.0, -19.0, 20.0, 19.0, self.head_base_local), rig.Th)
        if rig.features_changed(self._feat_last):
            slots[9] = None
        self._put(self._slot(9, -18.0, -20.0, 18.0, 20.0, lambda: self.features_local(rig)), rig.Th)
        self._put(self._slot(10, -21.0, -1.0, 21.0, 29.0, self.cap_local), rig.Th)
        if f.marotte.alpha > 0.02:
            self._put_item(self._slot(11, -16.0, -7.0, 16.0, 68.0, self.marotte_local), f.marotte)
        if f.orb.alpha > 0.02:
            self._put_item(self._slot(12, -11.0, -11.0, 11.0, 11.0, self.orb_local, 1.5), f.orb)
        if f.swirl.alpha > 0.02:
            self._put_item(self._slot(13, -10.0, -10.0, 10.0, 10.0, self.swirl_local, 1.5), f.swirl)
        if f.scroll.alpha > 0.02:
            wp = math.floor(pose.writeProgress * 20 + 0.5)
            if wp != self._scroll_last:
                self._scroll_last = wp
                slots[16] = None
            self._put_item(self._slot(16, -19.0, -15.0, 19.0, 15.0, lambda: self.scroll_local(wp / 20.0)), f.scroll)
        if f.quill.alpha > 0.02:
            self._put_item(self._slot(17, -10.0, -10.0, 10.0, 27.0, self.quill_local, 1.5), f.quill)
        if f.card.alpha > 0.02:
            self._put_item(self._card_sprite(f.cardFront), f.card)
        for i, b in enumerate(f.balls):
            if b.alpha > 0.02:
                ci = _BALL_COLS[i]
                self._put_item(self._slot(18 + i, -7.0, -7.0, 7.0, 7.0, lambda: self.ball_local(ci), 1.5), b)
        hand_sp = self._slot(21, -7.0, -7.0, 7.0, 7.0, self.hand_local, 1.5)
        for h in f.hands:
            self._put(hand_sp, h)
        if f.alert.alpha > 0.02:
            self._put_item(self._slot(22, -6.0, -9.0, 6.0, 15.0, self.alert_local, 1.5), f.alert)
        for d in f.dots:
            if d.alpha > 0.02:
                self._put_item(self._slot(23, -6.5, -6.5, 6.5, 6.5, self.dot_local, 2.0), d)
        if f.sweat.alpha > 0.02:
            self._put_item(self._keyed_sprite("sweat", -7.0, -5.0, 7.0, 7.0, self.sweat_local, 1.5), f.sweat)
        for s in f.stars:
            if s.alpha > 0.02:
                self._put_item(self._keyed_sprite("star", -7.0, -7.0, 7.0, 7.0,
                                                  lambda: self.star(0.0, 0.0, 4.2, 0.0, JC.gold, 5), 1.5), s)
        self._cur = world
        for q in rig.particles:
            it, front = rig.particle_item(q)
            if it.alpha > 0.02:
                self._put_item(self._particle_sprite(q.kind, q.color, front), it)
        cr.restore()

    # MARK: local drawing primitives
    def particle_local(self, kind, color, front):
        c = self.c
        if kind == CONFETTI:
            self.fill_rect(-0.5, -0.3, 1.0, 0.6, color)
        elif kind == SPARKLE:
            c.new_path()
            for i in range(8):
                a = i * PI / 4
                rr = 6.0 if i % 2 == 0 else 1.7
                if i == 0:
                    c.move_to(_cos(a) * rr, _sin(a) * rr)
                else:
                    c.line_to(_cos(a) * rr, _sin(a) * rr)
            c.close_path()
            self.col(color)
            c.fill()
        elif kind == PUFF:
            self.fill_oval(-7.0, -7.0, 14.0, 14.0, color)
        elif kind == INK:
            self.fill_oval(-2.0, -2.0, 4.0, 4.0, color)
        elif kind == CARD:
            self.card_local(front)
        else:  # ZZZ, NOTE: glyphs drawn un-flipped
            s = "z" if kind == ZZZ else "♪"
            c.save()
            c.scale(1.0, -1.0)
            c.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
            c.set_font_size(12.0)
            c.new_path()
            c.move_to(0.0, 0.0)
            c.text_path(s)
            self.col(color)
            c.fill_preserve()
            self.col(_BLACK)
            c.set_line_width(0.7)
            c.stroke()
            c.restore()

    def limb(self, l):
        c = self.c
        for colr, w in ((JC.ink, l.w + 4.2), (l.color, l.w), (_WHITE18, l.w * 0.3)):
            c.new_path()
            c.move_to(l.a[0], l.a[1])
            c.line_to(l.j[0], l.j[1])
            c.line_to(l.b[0], l.b[1])
            self.stroke_path(colr, w)

    def shadow_local(self):
        self.fill_oval(-26.0, -3.5, 52.0, 7.0, _BLACK)

    def sleeve_local(self, color):
        self.outlined_oval(-6.0, -5.5, 12.0, 11.0, color, 1.8)

    def hand_local(self):
        self.outlined_oval(-4.8, -4.8, 9.6, 9.6, JC.cream, 1.8)

    def shoe_local(self):
        """left shoe, sole at the origin, curled toe pointing to -x (the right shoe is mirrored by its transform)"""
        c = self.c
        c.new_path()
        c.move_to(6.0, 0.0)
        c.line_to(-8.0, 0.0)
        self.quad(-15.0, 0.0, -16.0, 8.0)
        self.quad(-13.0, 4.0, -10.0, 5.5)
        self.quad(-6.0, 7.5, -3.0, 7.0)
        c.line_to(5.0, 7.0)
        self.quad(8.0, 3.5, 6.0, 0.0)
        c.close_path()
        self.outlined(JC.crimsonDark, 1.8)
        self.bell(-16.5, 9.0, 2.4, 0.0)

    def bell(self, cx, cy, r, rot):
        self.outlined_oval(cx - r, cy - r, 2 * r, 2 * r, JC.gold, max(1.0, r * 0.35))
        self.fill_oval(cx - r * 0.55, cy + r * 0.1, r * 0.6, r * 0.5, _BELL_HI)
        self.line(cx - r * 0.5 * _cos(rot), cy - r * 0.5 * _sin(rot) - r * 0.25,
                  cx + r * 0.5 * _cos(rot), cy + r * 0.5 * _sin(rot) - r * 0.25, JC.goldDark, max(0.7, r * 0.22))

    def _torso_body(self):
        c = self.c
        c.new_path()
        c.move_to(-16.0, -3.0)
        x = -16.0
        while x < 16.0:
            c.line_to(x + 4, -10.0)
            c.line_to(x + 8, -3.0)
            x += 8.0
        self.quad(22.0, 13.0, 13.0, 32.0)
        self.quad(0.0, 37.0, -13.0, 32.0)
        self.quad(-22.0, 13.0, -16.0, -3.0)
        c.close_path()

    def torso_local(self):
        c = self.c
        self._torso_body()
        self.col(JC.crimson)
        c.fill_preserve()
        c.save()
        c.clip()
        c.new_path()
        for i in range(5):
            for j in range(7):
                self.diamond(-30.0 + 10 * j + (0.0 if i % 2 == 0 else 5.0), -10.0 + 11 * i, 5.0, 5.5)
        self.col(JC.amber)
        c.fill()
        g = cairo.LinearGradient(-20.0, 0.0, 20.0, 0.0)
        g.add_color_stop_rgba(0.0, 1.0, 1.0, 1.0, 0.16 * self.ga)
        g.add_color_stop_rgba(0.45, 0.0, 0.0, 0.0, 0.0)
        g.add_color_stop_rgba(1.0, 40 / 255.0, 0.0, 10 / 255.0, 0.22 * self.ga)
        c.rectangle(-20.0, -20.0, 40.0, 70.0)
        c.set_source(g)
        c.fill()
        self.fill_rect(-24.0, 4.5, 48.0, 4.5, JC.goldDark)
        self.fill_rect(-24.0, 6.0, 48.0, 2.0, JC.gold)
        c.restore()
        self._torso_body()
        self.stroke_path(JC.ink, 2.2)
        self.outlined_rrect(-3.5, 3.5, 7.0, 6.5, 1.5, JC.gold, 1.4)
        bx = -12.0
        while bx <= 12.001:
            self.bell(bx, -11.5, 2.3, 0.0)
            bx += 8.0

    def ruff_local(self):
        for row in range(2):
            for i in range(7):
                u = i / 6.0
                x = -15 + 30 * u
                y = 34.5 - 2.2 * _sin(PI * u) + (2.2 if row == 0 else 0.0)
                r = 4.6 if row == 0 else 5.0
                self.outlined_oval(x - r, y - r, 2 * r, 2 * r, JC.blush if row == 0 else JC.cream, 1.5)

    def tail_path(self, t):
        c = self.c
        base, mid, tip = t.base, t.mid, t.tip
        cc = (mid[0] * 2 - (base[0] + tip[0]) * 0.5, mid[1] * 2 - (base[1] + tip[1]) * 0.5)
        ax, ay = base
        bx, by = tip
        cx, cy = cc
        n = 14
        right = []
        lt = c.line_to
        c.new_path()
        for k in range(n + 1):
            tt = k / 14.0
            # tangent: central difference over +-0.02, clamped to [0, 1] (as the Swift/Kotlin source)
            t1 = tt + 0.02 if tt < 0.98 else 1.0
            t0 = tt - 0.02 if tt > 0.02 else 0.0
            u = 1 - tt
            px = ax * u * u + cx * 2 * u * tt + bx * tt * tt
            py = ay * u * u + cy * 2 * u * tt + by * tt * tt
            u1 = 1 - t1
            u0 = 1 - t0
            dx = (ax * u1 * u1 + cx * 2 * u1 * t1 + bx * t1 * t1) - (ax * u0 * u0 + cx * 2 * u0 * t0 + bx * t0 * t0)
            dy = (ay * u1 * u1 + cy * 2 * u1 * t1 + by * t1 * t1) - (ay * u0 * u0 + cy * 2 * u0 * t0 + by * t0 * t0)
            l = math.hypot(dx, dy)
            if l < 1e-6:
                tx, ty = 0.0, 1.0
            else:
                tx = dx / l
                ty = dy / l
            w = 5.0 + (1.4 - 5.0) * tt
            if k == 0:
                c.move_to(px - ty * w, py + tx * w)
            else:
                lt(px - ty * w, py + tx * w)
            right.append((px + ty * w, py - tx * w))
        for p in reversed(right):
            lt(p[0], p[1])
        c.close_path()

    def head_base_local(self):
        """face, cheeks and nose (head space, origin = face centre)"""
        c = self.c
        self.outlined_oval(-17.0, -16.0, 34.0, 32.0, JC.skin, 2.2)
        c.save()
        self.oval_path(-17.0, -16.0, 34.0, 32.0)
        c.clip()
        self.fill_oval(-20.0, -24.0, 40.0, 18.0, _FACE_SHADE)
        c.restore()
        self.fill_oval(-14.0, -7.5, 7.5, 5.5, _CHEEK)
        self.fill_oval(6.5, -7.5, 7.5, 5.5, _CHEEK)
        self.outlined_oval(-2.6, -4.6, 5.2, 5.2, JC.red, 1.2)
        self.fill_oval(-1.4, -2.4, 1.6, 1.4, _NOSE_HI)

    def _mouth_path(self, mx, my, wdt, s, o):
        c = self.c
        c.new_path()
        c.move_to(mx - wdt, my + 1.2 * s)
        self.quad(mx, my - 1.5 * s, mx + wdt, my + 1.2 * s)
        self.quad(mx, my - 2 * s - 11 * o, mx - wdt, my + 1.2 * s)
        c.close_path()

    def features_local(self, rig):
        """eyes, brows, mouth, tongue: the only part of the head that changes every frame"""
        c = self.c
        p = rig.pose
        for side in (-1.0, 1.0):
            cx = 6.2 * side
            cy = 1.5
            if p.dizzy > 0.5:
                spin = rig.now * 7 * side
                c.new_path()
                for k in range(25):
                    a = k * 0.55 + spin
                    r = k * 0.17
                    if k == 0:
                        c.move_to(cx + _cos(a) * r, cy + _sin(a) * r)
                    else:
                        c.line_to(cx + _cos(a) * r, cy + _sin(a) * r)
                self.stroke_path(JC.ink, 1.3)
            elif p.happy > 0.5:
                c.new_path()
                c.move_to(cx - 3.4, cy - 1.0)
                self.quad(cx, cy + 4.5, cx + 3.4, cy - 1.0)
                self.stroke_path(JC.ink, 1.9)
            elif p.eyeOpen < 0.15:
                c.new_path()
                c.move_to(cx - 3.6, cy + 0.5)
                self.quad(cx, cy - 2.8, cx + 3.6, cy + 0.5)
                self.stroke_path(JC.ink, 1.7)
            else:
                h = 5 * p.eyeOpen
                self.outlined_oval(cx - 4.1, cy - h, 8.2, 2 * h, JC.white, 1.4)
                c.save()
                self.oval_path(cx - 4.1, cy - h, 8.2, 2 * h)
                c.clip()
                px = cx + p.look[0] * 1.7
                py = cy + p.look[1] * 2 * min(1.0, p.eyeOpen)
                self.fill_oval(px - 2.6, py - 2.6, 5.2, 5.2, JC.ink)
                self.fill_oval(px + 0.2, py + 0.5, 1.8, 1.8, JC.white)
                c.restore()
            b = p.brow
            iy = cy + 7 + 1.6 * b + (-b * 2.2 if b < 0 else 0.0)
            oy = cy + 7 + 1.6 * b + (b * 0.8 if b < 0 else 0.0)
            self.line(cx - 2 * side, iy, cx + 4 * side, oy, JC.ink, 1.6)
        mx = 0.0
        my = -8.5
        s = p.smile
        o = clamp(p.mouthOpen)
        if p.dizzy > 0.5:
            c.new_path()
            c.move_to(mx - 5.0, my)
            for k in range(1, 9):
                c.line_to(mx - 5 + k * 1.25, my + (0.0 if k % 2 == 0 else 1.3))
            self.stroke_path(JC.ink, 1.4)
        elif o < 0.12:
            c.new_path()
            c.move_to(mx - 5.0, my + 0.8 * s)
            self.quad(mx, my - 4.5 * s, mx + 5.0, my + 0.8 * s)
            self.stroke_path(JC.ink, 1.7)
        else:
            wdt = 5 + 1.2 * o
            self._mouth_path(mx, my, wdt, s, o)
            self.col(JC.mouth)
            c.fill_preserve()
            c.save()
            c.clip()
            self.fill_oval(mx - 3.5, my - 2 * s - 9 * o, 7.0, 5.0, JC.rose)
            c.restore()
            self._mouth_path(mx, my, wdt, s, o)
            self.stroke_path(JC.ink, 1.5)
        if p.tongue > 0.5 and o < 0.3:
            self.outlined_oval(mx + 2, my - 3.2, 3.6, 3.6, JC.rose, 1.1)

    def _cap_path(self):
        c = self.c
        c.new_path()
        c.move_to(-18.0, 7.0)
        c.curve_to(-19.0, 25.0, 19.0, 25.0, 18.0, 7.0)
        c.close_path()

    def cap_local(self):
        c = self.c
        c.save()
        self._cap_path()
        c.clip()
        self.fill_rect(-20.0, 0.0, 20.0, 30.0, JC.crimson)
        self.fill_rect(0.0, 0.0, 20.0, 30.0, JC.amber)
        c.restore()
        self._cap_path()
        self.stroke_path(JC.ink, 2.1)
        c.new_path()
        c.move_to(-19.0, 5.0)
        self.quad(0.0, 2.0, 19.0, 5.0)
        c.line_to(18.5, 10.5)
        self.quad(0.0, 8.0, -18.5, 10.5)
        c.close_path()
        self.outlined(JC.crimsonDark, 1.8)
        for bx in _CAP_XS:
            c.new_path()
            self.diamond(bx, 7 - (1.2 if bx == 0 else 0.5), 2.0, 2.4)
            self.col(JC.gold)
            c.fill()

    def marotte_local(self):
        """scepter with a mini jester head; origin = bottom of the stick, pointing up"""
        c = self.c
        L = 46.0
        self.line(0.0, 0.0, 0.0, L, JC.ink, 5.6)
        self.line(0.0, 0.0, 0.0, L, JC.wood, 2.8)
        self.bell(0.0, 0.0, 2.4, 0.0)
        hx = 0.0
        hy = L + 5
        for s in (-1.0, 1.0):
            tx = hx + -_sin(s * 0.9) * 11
            ty = hy + _cos(s * 0.9) * 11
            c.new_path()
            c.move_to(hx - 3 * s, hy + 2)
            self.quad(hx - 6 * s, hy + 8, tx, ty)
            c.line_to(hx + 2 * s, hy + 3)
            c.close_path()
            self.outlined(JC.crimson if s < 0 else JC.amber, 1.3)
            self.bell(tx, ty, 1.9, 0.0)
        self.outlined_oval(hx - 5, hy - 5, 10.0, 10.0, JC.skin, 1.4)
        self.fill_oval(hx - 2.6, hy, 1.4, 1.6, JC.ink)
        self.fill_oval(hx + 1.2, hy, 1.4, 1.6, JC.ink)
        self.fill_oval(hx - 1, hy - 2, 2.0, 2.0, JC.red)

    def orb_local(self):
        c = self.c
        ga = self.ga
        # Swift's two-circle radial gradient: highlight centre (-2.5, 3) r 0 -> centre r 8.5
        g = cairo.RadialGradient(-2.5, 3.0, 0.0, 0.0, 0.0, 8.5)
        g.add_color_stop_rgba(0.0, 1.0, 210 / 255.0, 220 / 255.0, 0.95 * ga)
        g.add_color_stop_rgba(0.5, 232 / 255.0, 130 / 255.0, 140 / 255.0, 0.9 * ga)
        g.add_color_stop_rgba(1.0, 150 / 255.0, 30 / 255.0, 60 / 255.0, 0.85 * ga)
        self.oval_path(-8.5, -8.5, 17.0, 17.0)
        c.set_source(g)
        c.fill()
        self.oval_path(-8.5, -8.5, 17.0, 17.0)
        self.stroke_path(JC.ink, 1.6)
        self.fill_oval(-5.0, 2.5, 3.5, 2.5, _ORB_HI)

    def swirl_local(self):
        c = self.c
        for k in range(2):
            a0 = k * 2.6
            r = 4 + k * 2.2
            c.new_path()
            c.arc(0.0, 0.0, r, a0, a0 + 2.2)
            self.stroke_path(_SWIRL, 1.3)

    def scroll_local(self, progress):
        c = self.c
        rx, ry, rw, rh = -15.0, -11.0, 30.0, 22.0
        c.new_path()
        c.rectangle(rx, ry, rw, rh)
        self.outlined(JC.cream, 1.6)
        max_y = ry + rh
        for k in range(4):
            prog = clamp(progress - k)
            if prog <= 0:
                continue
            y = max_y - 5 - k * 4.2
            x0 = rx + 3
            x1 = x0 + 24 * prog
            c.new_path()
            c.move_to(x0, y)
            x = x0
            up = True
            while x < x1:
                x = min(x1, x + 1.6)
                c.line_to(x, y + (0.7 if up else -0.5))
                up = not up
            self.stroke_path(_SCRIPT, 0.9)
        for yy in (max_y, ry):
            self.outlined_rrect(rx - 2.5, yy - 2.3, rw + 5, 4.6, 2.3, JC.amberDark, 1.4)

    def quill_local(self):
        c = self.c
        c.new_path()
        c.move_to(0.0, -4.0)
        self.quad(-9.0, 10.0, 1.0, 24.0)
        self.quad(8.0, 12.0, 0.0, -4.0)
        c.close_path()
        self.outlined(JC.white, 1.3)
        self.line(0.0, -6.0, 0.8, 22.0, JC.rose, 1.0)
        self.line(0.0, -4.0, 0.0, -8.0, JC.ink, 1.6)

    def card_local(self, front):
        self.outlined_rrect(-5.0, -7.0, 10.0, 14.0, 1.6, JC.white if front else JC.crimson, 1.2)
        if front:
            self.c.new_path()
            self.diamond(0.0, 0.0, 2.6, 3.5)
            self.col(JC.crimson)
            self.c.fill()

    def ball_local(self, color):
        self.outlined_oval(-4.6, -4.6, 9.2, 9.2, color, 1.6)
        self.fill_oval(-2.6, 0.6, 2.6, 2.0, _BALL_HI)

    def alert_local(self):
        self.outlined_rrect(-2.6, 0.0, 5.2, 13.0, 2.6, JC.red, 1.6)
        self.outlined_oval(-2.8, -7.0, 5.6, 5.6, JC.red, 1.6)

    def dot_local(self):
        self.outlined_oval(-4.5, -4.5, 9.0, 9.0, JC.white, 1.1)

    def sweat_local(self):
        c = self.c
        c.new_path()
        c.move_to(0.0, 5.0)
        self.quad(4.5, -2.0, 0.0, -2.5)
        self.quad(-4.5, -2.0, 0.0, 5.0)
        self.outlined(JC.sweat, 1.2)

    def star(self, cx, cy, r, rot, fill, points=5):
        c = self.c
        c.new_path()
        for k in range(points * 2):
            a = rot + k * PI / points + PI / 2
            rr = r if k % 2 == 0 else r * 0.45
            if k == 0:
                c.move_to(cx + _cos(a) * rr, cy + _sin(a) * rr)
            else:
                c.line_to(cx + _cos(a) * rr, cy + _sin(a) * rr)
        c.close_path()
        self.outlined(fill, 1.1)
