"""GTK shell pieces that work without a window: config writes, rig fallback, frame pacing, headless painting."""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    import cairo  # noqa: F401
    from jester_linux import app as A
    from jester_linux import pack as P
except (ImportError, ValueError) as e:     # gi / pycairo missing on this interpreter
    A = None
    SKIP = str(e)

REPO_PACKS = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "packs")


class FakeRig:
    def __init__(self, t0=0.0):
        self.zoom, self.key, self.wants_high_fps, self.on_sound = 1.0, "sleep", False, None
        self.requests, self.steps = [], []

    @property
    def ground_pad(self):
        return 10 + 12 * self.zoom

    def size(self):
        return (int(170 * self.zoom), int(205 * self.zoom + self.ground_pad))

    def request(self, state, tool=""):
        self.requests.append((state, tool))
        self.key = state

    def step(self, time, drag, touch, w, h):
        self.steps.append((drag, touch, w, h))

    def draw(self, cr, w, h):
        cr.set_source_rgba(1, 0, 0, 1)
        cr.rectangle(w / 4, h / 4, w / 2, h / 2)
        cr.fill()


@unittest.skipIf(A is None, "gi / cairo not available")
class TestConfig(unittest.TestCase):
    def test_update_keeps_unknown_keys(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "sub", "config.json")
            self.assertTrue(A.update_config(p, {"x": 1}))
            with open(p, "w") as f:
                json.dump({"voice": "always", "custom": [1, 2]}, f)
            self.assertTrue(A.update_config(p, {"size": 1.4}))
            with open(p) as f:
                self.assertEqual(json.load(f), {"voice": "always", "custom": [1, 2], "size": 1.4})

    def test_refuses_to_clobber_broken_json(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "config.json")
            with open(p, "w") as f:
                f.write("{oops")
            self.assertFalse(A.update_config(p, {"x": 1}))
            with open(p) as f:
                self.assertEqual(f.read(), "{oops")

    def test_size_and_fps_clamps(self):
        self.assertEqual(A.cfg_size({}), 1.0)
        self.assertEqual(A.cfg_size({"size": 9}), 2.5)
        self.assertEqual(A.cfg_size({"size": 0.1}), 0.5)
        self.assertEqual(A.cfg_size({"size": True}), 1.0)
        self.assertEqual(A.cfg_fps_cap({}), 30.0)
        self.assertEqual(A.cfg_fps_cap({"fps": 500}), 144.0)

    def test_paths_honour_home(self):
        p = A.Paths("/h")
        self.assertEqual(p.sessions, "/h/.cache/jester/sessions")
        self.assertEqual(p.config, "/h/.config/jester/config.json")
        self.assertEqual(p.user_bots, "/h/.config/jester/bots")


@unittest.skipIf(A is None, "gi / cairo not available")
class TestBodies(unittest.TestCase):
    def test_rig_import_failure_falls_back(self):
        saved = sys.modules.get("jester_linux.rig")
        sys.modules["jester_linux.rig"] = None          # makes `from .rig import ...` raise ImportError
        try:
            self.assertIsNone(A.load_rig_class())
        finally:
            if saved is None:
                del sys.modules["jester_linux.rig"]
            else:
                sys.modules["jester_linux.rig"] = saved

    def test_rig_body_pacing_and_drag(self):
        pk = P.Pack.load(os.path.join(REPO_PACKS, "jester"))
        b = A.RigBody(FakeRig, pk, 1.5)
        self.assertAlmostEqual(b.rig.zoom, pk.scale * 1.5)
        self.assertEqual(b.rig.accent, (230 / 255, 57 / 255, 70 / 255, 1.0))
        self.assertEqual(b.fps(60), 15.0)                # asleep
        b.set_state("working", "Bash", 0)
        self.assertEqual(b.rig.requests[-1], ("working", "Bash"))
        self.assertEqual(b.fps(60), 20.0)                # calm
        b.rig.wants_high_fps = True
        self.assertEqual(b.fps(48), 48)                  # fast moves: the cap
        b.step(1.0, (3.0, -2.0), (5.0, 6.0))
        self.assertEqual(b.rig.steps[-1], ((3.0, -2.0), (5.0, 6.0), float(b.w), float(b.h)))

    def test_pixel_body_size_scales(self):
        pk = P.Pack.load(os.path.join(REPO_PACKS, "pixel"))
        small, large = A.PixelBody(pk, 0.75), A.PixelBody(pk, 1.4)
        self.assertLess(small.size()[0], large.size()[0])
        self.assertEqual(small.fps(60), 20.0)


@unittest.skipIf(A is None, "gi / cairo not available")
class TestScene(unittest.TestCase):
    def paint(self, sc):
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, sc.W, sc.H)
        sc.paint(cairo.Context(surf), 1.0)
        surf.flush()
        return surf

    @staticmethod
    def alpha(surf, x, y):
        data = surf.get_data()
        i = y * surf.get_stride() + x * 4
        return data[i + 3] if sys.byteorder == "little" else data[i]

    def test_bubble_geometry_and_input_region(self):
        pk = P.Pack.load(os.path.join(REPO_PACKS, "jester"))
        sc = A.Scene(A.RigBody(FakeRig, pk, 1.0), pk.accent, 108)
        self.assertEqual(sc.bot_x + sc.bot_w, sc.W)
        self.assertEqual(sc.bot_y + sc.bot_h, sc.H)
        self.assertEqual(sc.input_rects(), [sc.click_rect()])
        self.assertTrue(sc.set_text("✓ done: demo\n(click: open · right-click: dismiss)"))
        self.assertFalse(sc.set_text("✓ done: demo\n(click: open · right-click: dismiss)"))
        bx, by, bw, bh = sc.bubble.rect
        self.assertGreaterEqual(bx, 4)
        self.assertGreaterEqual(by, 0)
        self.assertLessEqual(bx + bw, sc.W)
        self.assertTrue(bx + bw == sc.bot_x + 30 or bx == 4)    # Mac: right edge 30 px into the bot, else pinned left
        sc.advance(0.1)
        self.assertFalse(sc.bubble_visible())        # still fading in (alpha 1/3)
        sc.advance(0.3)
        self.assertTrue(sc.bubble_visible())
        self.assertIn(sc.bubble.rect, sc.input_rects())
        sc.set_text(None)
        sc.advance(1.0)
        self.assertFalse(sc.bubble_visible())
        self.assertEqual(sc.bubble.full, "")

    def test_streaming_text_keeps_typing(self):
        pk = P.Pack.load(os.path.join(REPO_PACKS, "pixel"))
        sc = A.Scene(A.PixelBody(pk, 1.0), pk.accent)
        sc.set_text("abc")
        sc.advance(0.05)
        shown = sc.bubble.shown
        self.assertFalse(sc.set_text("abcdef"))     # continuation: no restart, no babble
        self.assertEqual(sc.bubble.shown, shown)

    def test_paint_transparent_background_and_body(self):
        pk = P.Pack.load(os.path.join(REPO_PACKS, "pixel"))
        body = A.PixelBody(pk, 1.0)
        body.set_state("idle", "", 0.0)
        sc = A.Scene(body, pk.accent)
        sc.set_text("hello there")
        sc.advance(1.0)
        surf = self.paint(sc)
        self.assertEqual(self.alpha(surf, 0, sc.H - 1), 0)                     # outside: transparent
        cx, cy = sc.bot_x + sc.bot_w // 2, sc.bot_y + sc.bot_h // 2
        self.assertGreater(self.alpha(surf, cx, cy), 200)                       # the robot body
        bx, by, bw, bh = sc.bubble.rect
        self.assertGreater(self.alpha(surf, bx + bw // 2, by + bh // 2), 150)  # the bubble glass

    def test_paint_without_compositor(self):
        """No compositor: the X shape mask is cut from the painted pixels."""
        pk = P.Pack.load(os.path.join(REPO_PACKS, "pixel"))
        sc = A.Scene(A.PixelBody(pk, 1.0), pk.accent)
        sc.composited = False
        surf = self.paint(sc)
        region = A.Gdk.cairo_region_create_from_surface(surf)
        self.assertFalse(region.is_empty())
        ext = region.get_extents()
        self.assertGreaterEqual(ext.x, sc.bot_x)
        self.assertLessEqual(ext.x + ext.width, sc.W)
        cx, cy = sc.bot_x + sc.bot_w // 2, sc.bot_y + sc.bot_h // 2
        self.assertTrue(region.contains_point(cx, cy))
        self.assertFalse(region.contains_point(1, 1))


if __name__ == "__main__":
    unittest.main()
