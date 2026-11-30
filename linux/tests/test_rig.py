#!/usr/bin/python3
"""Rig tests (mirror the Android JesterRigTest.kt, plus headless cairo draw checks).

Run from the repo root:
    /usr/bin/python3 -m unittest discover -s linux/tests -p 'test_rig*.py'
"""

import math
import os
import random
import sys
import unittest

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from jester_linux.rig import JesterRig, key_for, STATES, SOUNDS  # noqa: E402
from jester_linux.rig_core import pt_finite, aff_finite  # noqa: E402

try:
    import cairo
except ImportError:  # pragma: no cover - the real interpreter has pycairo
    cairo = None


def _surface(rig):
    w, h = rig.size()
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
    return surf, cairo.Context(surf), w, h


class JesterRigTest(unittest.TestCase):
    def run_state(self, state, tool="", seconds=5.0, draw_every=0):
        rig = JesterRig(0.0)
        sounds = []
        rig.on_sound = sounds.append
        rig.request(state, tool)
        dt = 1.0 / 120
        n = int(seconds / dt)
        surfs = None
        if draw_every and cairo is not None:
            surfs = [_surface(rig), _surface(rig)]
        for i in range(1, n + 1):
            t = i * dt
            rig.step(t, (3.0 if i % 200 < 5 else 0.0, 0.0), (120.0, 80.0) if i % 3 == 0 else None, 200.0, 200.0)
            f = rig.frame()
            self.assertTrue(f.is_finite(), "NaN in frame for %s/%s at t=%s" % (state, tool, t))
            self.assertTrue(rig.pose.is_finite(), "NaN in pose for %s/%s at t=%s" % (state, tool, t))
            for q in rig.particles:
                it, _front = rig.particle_item(q)
                self.assertTrue(pt_finite(q.p) and aff_finite(it.xf))
            for tl in rig.tails:
                self.assertTrue(pt_finite(tl.tip) and pt_finite(tl.mid))
            if surfs and i % draw_every == 0:
                # both renderers, so every sprite/vector code path runs headless
                for k, (_s, cr, w, h) in enumerate(surfs):
                    rig.use_sprites = (k == 0)
                    rig.draw(cr, w, h)
        self.assertEqual(key_for(state, tool), rig.key)
        return sounds

    def test_every_state_stays_finite(self):
        for s in ("sleep", "idle", "thinking", "waiting", "remind", "done", "error", "bogus"):
            self.run_state(s, draw_every=7)
        for tool in ("Edit", "Read", "Bash", "Agent"):
            self.run_state("working", tool, draw_every=7)

    def test_idle_tricks_stay_finite(self):
        random.seed(1)
        self.run_state("idle", seconds=60.0, draw_every=5)

    def test_every_idle_trick_draws(self):
        for trick in range(6):
            rig = JesterRig(0.0)
            rig.request("idle")
            t = 0.0
            for _ in range(240):
                t += 1.0 / 60
                rig.step(t, (0.0, 0.0), (40.0, 150.0), 200.0, 200.0)
            rig._trick = trick
            rig._trick_start = t
            rig._fired.discard("trick")
            surf, cr, w, h = _surface(rig)
            for i in range(int(rig._trick_length(trick) * 60)):
                t += 1.0 / 60
                rig.step(t, (0.0, 0.0), (40.0, 150.0), 200.0, 200.0)
                self.assertTrue(rig.pose.is_finite() and rig.frame().is_finite())
                rig.use_sprites = i % 2 == 0
                rig.draw(cr, w, h)

    def test_done_fires_boing(self):
        s = self.run_state("done", seconds=3.0)
        self.assertIn("boing", s, s)
        self.assertTrue("whoosh" in s and "tada" in s and "giggle" in s)

    def test_error_fires_thud(self):
        s = self.run_state("error", seconds=2.0)
        self.assertIn("thud", s, s)
        self.assertIn("slide", s)

    def test_sound_names_are_known(self):
        for st in ("done", "error", "waiting", "remind"):
            for name in self.run_state(st, seconds=3.0):
                self.assertIn(name, SOUNDS)

    def test_key_mapping(self):
        self.assertEqual("working:scribe", JesterRig.key_for("working", "Write"))
        self.assertEqual("working:read", JesterRig.key_for("working", "Grep"))
        self.assertEqual("working:fast", JesterRig.key_for("working", "Bash"))
        self.assertEqual("working:juggle", JesterRig.key_for("working", "Task"))
        self.assertEqual("idle", JesterRig.key_for("nonsense", ""))
        for s in STATES:
            self.assertTrue(key_for(s, "").startswith(s))

    def test_request_holds_non_urgent_changes(self):
        rig = JesterRig(0.0)
        rig.request("thinking")
        rig.step(0.1, (0.0, 0.0), None, 200.0, 200.0)
        self.assertEqual("sleep", rig.key)  # shown < 0.6 s
        rig.step(0.7, (0.0, 0.0), None, 200.0, 200.0)
        self.assertEqual("thinking", rig.key)
        rig.request("error")  # urgent: immediate
        rig.step(0.75, (0.0, 0.0), None, 200.0, 200.0)
        self.assertEqual("error", rig.key)
        self.assertTrue(rig.wants_high_fps)

    def test_size_and_ground_pad(self):
        rig = JesterRig()
        rig.zoom = 1.0
        self.assertAlmostEqual(22.0, rig.ground_pad)
        self.assertEqual((170, 227), rig.size())
        rig.zoom = 2.0
        self.assertEqual((340, int(410 + 34)), rig.size())

    @unittest.skipIf(cairo is None, "pycairo missing")
    def test_draw_paints_inside_view_and_zoom_rebakes(self):
        rig = JesterRig(0.0)
        rig.request("idle")
        t = 0.0
        for _ in range(120):
            t += 1.0 / 60
            rig.step(t, (0.0, 0.0), None, 200.0, 200.0)
        for zoom in (1.0, 1.7):
            rig.zoom = zoom
            for sprites in (True, False):
                rig.use_sprites = sprites
                surf, cr, w, h = _surface(rig)
                rig.draw(cr, w, h)
                surf.flush()
                data = surf.get_data()
                stride = surf.get_stride()
                # some opaque pixels near the feet (ground line) and none in the top-left corner
                gy = int(h - rig.ground_pad - 3 * zoom)
                row = bytes(data[gy * stride:(gy + 1) * stride])
                self.assertTrue(any(row[i + 3] > 200 for i in range(0, w * 4, 4)), "no feet at zoom %s" % zoom)
                self.assertEqual(0, data[3], "top-left corner painted")
            if rig._painter is not None:
                self.assertEqual(zoom * 1.5, rig._painter._bake_scale)


if __name__ == "__main__":
    unittest.main()
