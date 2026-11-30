"""End-to-end test of the built linux/hook binary: real process, temp HOME, stdout silence and exit code."""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

HOOK_DIR = Path(__file__).resolve().parent.parent / "hook"


@unittest.skipUnless(shutil.which("go"), "go not installed")
class TestHookBinary(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        cls.bin = cls.tmp / "jester-hook"
        env = dict(os.environ, GOCACHE=str(cls.tmp / "gocache"))
        subprocess.run(["go", "build", "-o", str(cls.bin), "."], cwd=HOOK_DIR, env=env, check=True)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, True)

    def setUp(self):
        self.home = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.home, True)

    def fire(self, event, payload, **env):
        e = {"PATH": os.environ["PATH"], "HOME": str(self.home), **env}
        data = payload if isinstance(payload, str) else json.dumps(payload)
        return subprocess.run([str(self.bin), event], input=data, env=e, capture_output=True, text=True, timeout=10)

    def session(self, sid):
        return json.loads((self.home / ".cache/jester/sessions" / f"{sid}.json").read_text())

    def test_full_turn(self):
        for ev, extra in [("SessionStart", {}), ("UserPromptSubmit", {"prompt": "hi"}),
                          ("PreToolUse", {"tool_name": "Edit", "tool_input": {"file_path": "/a/b.py"}}),
                          ("Stop", {"last_assistant_message": "done"})]:
            r = self.fire(ev, {"session_id": "s1", "cwd": "/p/q", **extra}, WINDOWID="42")
            self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "", ""))
        s = self.session("s1")
        self.assertEqual((s["state"], s["project"], s["last_reply"], s["needs_summary"]), ("done", "q", "done", True))
        self.assertEqual(s["window_id"], 42)
        self.assertIsInstance(s["ancestors"], list)
        self.assertIsInstance(s["host_pid"], int)
        self.assertIn("host_app", s)

    def test_junk_exits_zero_silently(self):
        for junk in ["", "x", "{", '{"session_id":"../../etc/passwd"}']:
            r = self.fire("Stop", junk)
            self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "", ""), junk)
        self.assertFalse((self.home / ".cache").exists())

    def test_child_and_disabled(self):
        self.assertEqual(self.fire("Stop", {"session_id": "a"}, JESTER_CHILD="1").returncode, 0)
        self.assertFalse((self.home / ".cache").exists())
        (self.home / ".cache/jester").mkdir(parents=True)
        (self.home / ".cache/jester/disabled").write_text("")
        self.fire("Stop", {"session_id": "a"})
        self.assertFalse((self.home / ".cache/jester/sessions").exists())

    def test_hub_note_blocks(self):
        (self.home / ".config/jester").mkdir(parents=True)
        (self.home / ".config/jester/hub.json").write_text('{"url":"http://h"}')
        r = self.fire("UserPromptSubmit", {"session_id": "a", "prompt": "jester: call mom"})
        self.assertEqual(r.returncode, 0)
        self.assertEqual(json.loads(r.stdout)["decision"], "block")
        self.assertEqual(len(list((self.home / ".cache/jester/outbox").glob("*.json"))), 1)


if __name__ == "__main__":
    unittest.main()
