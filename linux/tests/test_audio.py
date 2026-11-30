"""Sound synthesis (never plays anything: no player command is configured)."""
import os
import random
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from jester_linux import audio as A  # noqa: E402


class TestSynth(unittest.TestCase):
    def test_effects_peak_and_length(self):
        rng = random.Random(3)
        expect = {"boing": 0.6, "slide": 0.45, "thud": 0.7, "flick": 0.45, "tinkle": 0.3}
        for name, pk in expect.items():
            s = A.effect(name, rng)
            self.assertTrue(s, name)
            self.assertAlmostEqual(max(abs(v) for v in s), pk, places=6)
        self.assertEqual(len(A.effect("boing")), A.n(0.6))
        self.assertIsNone(A.effect("nope"))

    def test_babble_is_stable_per_line(self):
        a = A.babble_samples("demo is done")
        b = A.babble_samples("demo is done")
        c = A.babble_samples("something else entirely")
        self.assertEqual(a, b)
        self.assertNotEqual(a, c)
        self.assertIsNone(A.babble_samples("123 !!"))
        self.assertAlmostEqual(max(abs(v) for v in a), 0.4, places=6)

    def test_splitmix_matches_reference(self):
        r = A.SplitMix64(0)
        self.assertEqual(r.next(), 0xE220A8397B1DCDAF)   # SplitMix64 reference output for seed 0
        self.assertEqual(A.fnv1a(""), 14695981039346656037)

    def test_pcm16(self):
        pcm = A.to_pcm16([0.0, 1.0, -1.0, 2.0], 1.0)
        self.assertEqual(len(pcm), 8)
        self.assertEqual(pcm[2:4], (32767).to_bytes(2, "little", signed=True))
        self.assertEqual(pcm[6:8], (32767).to_bytes(2, "little", signed=True))   # clipped
        self.assertEqual(A.to_pcm16([0.5], 0.0), b"\x00\x00")


class TestPlayer(unittest.TestCase):
    def test_no_command_plays_nothing(self):
        a = A.Audio(command=[])
        self.assertFalse(a.play("boing"))
        self.assertFalse(a.babble("hello"))
        self.assertIsNone(a.thread)

    def test_min_gap(self):
        a = A.Audio(command=[])
        a.command = ["true"]
        a._put = lambda job: True          # do not start the worker
        self.assertTrue(a.play("boing", min_gap=10))
        self.assertFalse(a.play("boing", min_gap=10))
        self.assertTrue(a.play("thud", min_gap=10))
        self.assertFalse(a.play("not-an-effect"))

    def test_pipe_to_player_command(self):
        """The worker synthesises and pipes PCM to the player's stdin (a file sink here, never a sound device)."""
        import tempfile
        import time
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "pcm")
            sink = [sys.executable, "-c", "import sys; open(sys.argv[1], 'wb').write(sys.stdin.buffer.read())", out]
            a = A.Audio(command=sink)
            a.volume = 0.5
            self.assertTrue(a.play("flick"))
            want = 2 * len(A.effect("flick"))
            deadline = time.time() + 10
            while time.time() < deadline and not (os.path.exists(out) and os.path.getsize(out) == want):
                time.sleep(0.05)
            for p in list(a.procs):
                p.wait(timeout=5)
            self.assertEqual(os.path.getsize(out), want)

    def test_voice_rate_limit(self):
        v = A.Voice()
        v.available = False                # never spawn spd-say in tests
        t = [100.0]
        self.assertFalse(v.speak("hi", "k", min_gap=20, clock=lambda: t[0]))
        self.assertEqual(v.last_spoken["k"], 100.0)
        t[0] = 110.0
        v.speak("hi", "k", min_gap=20, clock=lambda: t[0])
        self.assertEqual(v.last_spoken["k"], 100.0)
        t[0] = 121.0
        v.speak("hi", "k", min_gap=20, clock=lambda: t[0])
        self.assertEqual(v.last_spoken["k"], 121.0)


if __name__ == "__main__":
    unittest.main()
