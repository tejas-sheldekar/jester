"""Bot pack loader (port of the macOS Pack) and the pixel helpers."""
import json
import os
import struct
import sys
import tempfile
import unittest
import zlib

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from jester_linux import pack as P  # noqa: E402
from jester_linux import render as R  # noqa: E402

REPO_PACKS = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "packs")

PARTS = """# test
@palette
r 255 0 0
g 0 255 0

@layer body 0 0
rr
r.
@layer eye 1 1
g
"""


def write_pack(d, manifest, parts=PARTS):
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "bot.json"), "w") as f:
        json.dump(manifest, f)
    if parts is not None:
        with open(os.path.join(d, "parts.px"), "w") as f:
            f.write(parts)


def tiny_png(path, w, h):
    raw = b"".join(b"\x00" + b"\xff\x00\x00\xff" * w for _ in range(h))

    def chunk(t, data):
        return struct.pack(">I", len(data)) + t + data + struct.pack(">I", zlib.crc32(t + data) & 0xFFFFFFFF)
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)) + \
        chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")
    with open(path, "wb") as f:
        f.write(png)


class TestParts(unittest.TestCase):
    def test_parse(self):
        pal, layers, (w, h) = P.parse_parts(PARTS)
        self.assertEqual(pal, {"r": (255, 0, 0), "g": (0, 255, 0)})
        self.assertEqual(layers["eye"], (1, 1, ["g"]))
        self.assertEqual((w, h), (2, 2))

    def test_bad_lines_skipped(self):
        pal, layers, _ = P.parse_parts("@palette\nx 300 0 0\ny 1 2\nz 1 2 3\n@layer bad a b\n..\n@layer ok 0 0\nz\n")
        self.assertEqual(pal, {"z": (1, 2, 3)})
        self.assertEqual(list(layers), ["ok"])


class TestPack(unittest.TestCase):
    def test_render_layers_offsets_and_clip(self):
        with tempfile.TemporaryDirectory() as d:
            write_pack(d, {"parts": "parts.px", "states": {"idle": [["body", "eye"]],
                                                           "working": [["body", {"layer": "eye", "dx": -1, "dy": -5}]]}})
            p = P.Pack.load(d)
            self.assertEqual((p.width, p.height), (2, 2))
            img = p.render(p.frames("idle")[0].items)
            self.assertEqual(P.pixel(img, 2, 0, 0), (255, 0, 0, 255))
            self.assertEqual(P.pixel(img, 2, 1, 1), (0, 255, 0, 255))
            self.assertEqual(P.pixel(img, 2, 1, 0), (255, 0, 0, 255))
            self.assertEqual(P.pixel(img, 2, 0, 1), (255, 0, 0, 255))
            img2 = p.render(p.frames("working")[0].items)
            self.assertEqual(P.pixel(img2, 2, 1, 1), (0, 0, 0, 0))      # eye shifted off the canvas: clipped

    def test_fallbacks(self):
        with tempfile.TemporaryDirectory() as d:
            write_pack(d, {"parts": "parts.px", "states": {"idle": [["body"]], "waiting": [["eye"]],
                                                           "working": [["body", "eye"]]}})
            p = P.Pack.load(d)
            self.assertEqual(p.anim_key("remind"), "waiting")
            self.assertEqual(p.anim_key("thinking"), "working")
            self.assertEqual(p.anim_key("done"), "idle")
            self.assertEqual(p.anim_key("nonsense"), "idle")
            self.assertIs(p.frames("remind"), p.states["waiting"])

    def test_requires_idle_unless_rig(self):
        with tempfile.TemporaryDirectory() as d:
            write_pack(d, {"parts": "parts.px", "states": {"working": [["body"]]}})
            with self.assertRaises(P.PackError):
                P.Pack.load(d)
            write_pack(d, {"rig": "jester", "size": [170, 205], "scale": 0.8, "states": {}}, parts=None)
            p = P.Pack.load(d)
            self.assertEqual((p.rig, p.scale, p.accent), ("jester", 0.8, P.DEFAULT_ACCENT))

    def test_bad_json(self):
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "bot.json"), "w") as f:
                f.write("{nope")
            with self.assertRaises(P.PackError):
                P.Pack.load(d)

    def test_png_frames_and_size(self):
        with tempfile.TemporaryDirectory() as d:
            tiny_png(os.path.join(d, "a.png"), 5, 7)
            write_pack(d, {"states": {"idle": ["a.png", {"png": "../../etc/a.png"}, {"png": "missing.png"}]}}, parts=None)
            p = P.Pack.load(d)
            self.assertEqual((p.width, p.height), (5, 7))
            self.assertEqual(len(p.frames("idle")), 2)      # path escape is reduced to the basename inside the pack
            self.assertTrue(all(f.png.startswith(d) for f in p.frames("idle")))
            self.assertEqual(P.png_size(os.path.join(d, "bot.json")), None)

    def test_accent_scale_and_stamp(self):
        with tempfile.TemporaryDirectory() as d:
            write_pack(d, {"parts": "parts.px", "accent": [300, -4, 12.6], "scale": 999, "fps": 0,
                           "states": {"idle": [["body"]]}})
            p = P.Pack.load(d)
            self.assertEqual(p.accent, (255, 0, 13))
            self.assertEqual((p.scale, p.fps), (4.0, 6.0))
            self.assertGreater(p.stamp, 0)

    def test_locate_and_available(self):
        with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
            write_pack(os.path.join(a, "mine"), {"parts": "parts.px", "states": {"idle": [["body"]]}})
            write_pack(os.path.join(b, "mine"), {"parts": "parts.px", "states": {"idle": [["body"]]}})
            write_pack(os.path.join(b, "other"), {"parts": "parts.px", "states": {"idle": [["body"]]}})
            os.makedirs(os.path.join(b, "empty"))
            self.assertEqual(P.locate("mine", [a, b]), os.path.join(a, "mine"))
            self.assertIsNone(P.locate("../mine", [a, b]))
            self.assertIsNone(P.locate("nope", [a, b]))
            self.assertEqual(P.available([a, b]), ["mine", "other"])
            self.assertFalse(P.valid_name(".."))
            self.assertFalse(P.valid_name(None))

    def test_bundled_repo_packs(self):
        px = P.Pack.load(os.path.join(REPO_PACKS, "pixel"))
        self.assertIsNone(px.rig)
        self.assertGreater(px.width, 0)
        for st in P.STATES:
            self.assertTrue(px.frames(st))
            img = px.render(px.frames(st)[0].items)
            self.assertEqual(len(img), px.width * px.height * 4)
        jp = P.Pack.load(os.path.join(REPO_PACKS, "jester"))
        self.assertEqual(jp.rig, "jester")
        self.assertIn(os.path.normpath(REPO_PACKS), [os.path.normpath(d) for d in P.bundled_dirs()])


class TestRender(unittest.TestCase):
    def test_argb32_premultiplied(self):
        out = R.to_cairo_argb32(bytes([200, 100, 50, 255, 200, 100, 50, 128]), "little")
        self.assertEqual(list(out[:4]), [50, 100, 200, 255])
        self.assertEqual(list(out[4:]), [25, 50, 100, 128])
        self.assertEqual(list(R.to_cairo_argb32(bytes([1, 2, 3, 255]), "big")), [255, 1, 2, 3])

    def test_glow_mask(self):
        alpha = bytes([0, 255, 0, 0])
        mask, gw, gh, pad = R.glow_mask(alpha, 2, 2, pad=6, radius=1, passes=1)
        self.assertEqual((gw, gh, pad), (14, 14, 6))
        self.assertAlmostEqual(max(mask), 1.0)
        self.assertEqual(mask[0], 0.0)                       # far corner untouched
        self.assertAlmostEqual(mask[6 * 14 + 7], 1.0)        # the opaque pixel (x=1, y=0) is the peak

    def test_curves(self):
        self.assertEqual(R.anim_fps("sleep", 6), 1.5)
        self.assertEqual(R.anim_fps("working", 6), 9)
        self.assertGreaterEqual(R.bob_lift("idle", 2, 4, 1.0), 0)
        self.assertLessEqual(R.bob_lift("waiting", 2, 4, 0.4), R.bob_headroom(2, 4))
        self.assertEqual(R.glow_strength("idle", 3), 0.6)


if __name__ == "__main__":
    unittest.main()
