"""Controller rules ported from the macOS Mascot: poses, the four nudges, bubble text, dismiss, click targets."""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from jester_linux import sessions as S  # noqa: E402

T0 = 1_800_000_000.0


def sess(sid="a", state="idle", ts=T0, **kw):
    d = {"session_id": sid, "project": kw.pop("project", "proj-" + sid), "cwd": "/w/" + sid, "state": state, "ts": ts}
    d.update(kw)
    return S.Session(d)


def feed(ctl, now, *ss):
    ctl.update({s.id: s for s in ss}, now)
    return ctl.display(now)


class TestSessionParse(unittest.TestCase):
    def test_fields_and_defaults(self):
        s = S.Session({"session_id": "x", "ts": 5, "ancestors": [10, "bad", 1, True, 20], "window_id": 77,
                       "host_app": "/usr/bin/kitty"})
        self.assertEqual(s.project, "?")
        self.assertEqual(s.state, "idle")
        self.assertEqual(s.ancestors, [10, 20])
        self.assertEqual(s.window_id, 77)
        self.assertEqual(s.host_name, "kitty")
        self.assertIsNone(s.waiting_since)
        self.assertEqual(S.Session({"session_id": "y", "ts": "nope", "window_id": "z"}).ts, 0.0)

    def test_load_sessions_validates_and_prunes(self):
        with tempfile.TemporaryDirectory() as d:
            def w(name, obj):
                with open(os.path.join(d, name), "w") as f:
                    f.write(obj if isinstance(obj, str) else json.dumps(obj))
            w("good.json", {"session_id": "good", "ts": T0, "state": "working"})
            w("old.json", {"session_id": "old", "ts": T0 - 8 * 86400})
            w("evil.json", {"session_id": "../x", "ts": T0})
            w("broken.json", "{not json")
            w("list.json", [1, 2])
            w("notes.txt", "x")
            got = S.load_sessions(d, T0)
            self.assertEqual(sorted(got), ["good"])
            self.assertFalse(os.path.exists(os.path.join(d, "old.json")))
            self.assertEqual(S.load_sessions(os.path.join(d, "missing"), T0), {})


class TestPose(unittest.TestCase):
    def setUp(self):
        self.c = S.Controller()

    def test_no_sessions_sleeps(self):
        d = self.c.display(T0)
        self.assertEqual((d.state, d.text, d.target), ("sleep", None, ""))

    def test_latest_session_drives_pose(self):
        d = feed(self.c, T0 + 1, sess("a", "working", T0, tool="Bash"), sess("b", "thinking", T0 - 50))
        self.assertEqual((d.state, d.tool, d.target, d.text), ("working", "Bash", "a", None))

    def test_ended_and_stale_sessions_ignored(self):
        d = feed(self.c, T0 + 1, sess("a", "ended", T0), sess("b", "working", T0 - 31 * 60))
        self.assertEqual(d.state, "sleep")

    def test_done_then_idle_then_sleep(self):
        s = sess("a", "done", T0, done_at=T0)
        self.c.user_is_in = lambda s: True          # no reminder: pose only
        self.assertEqual(feed(self.c, T0 + 1, s).state, "done")
        self.assertEqual(feed(self.c, T0 + 21, s).state, "idle")
        i = sess("a", "idle", T0)
        self.assertEqual(feed(self.c, T0 + 4 * 60, i).state, "idle")
        self.assertEqual(feed(self.c, T0 + 6 * 60, i).state, "sleep")

    def test_error_turns_into_working(self):
        s = sess("a", "error", T0, detail="Bash failed")
        self.assertEqual(feed(self.c, T0 + 2, s).state, "error")
        self.assertEqual(feed(self.c, T0 + 9, s).state, "working")

    def test_waiting_session_outranks_latest(self):
        d = feed(self.c, T0 + 1, sess("a", "working", T0), sess("w", "waiting", T0 - 10, waiting_since=T0 - 10))
        self.assertEqual((d.state, d.target), ("waiting", "w"))

    def test_show_activity_texts(self):
        self.c.configure({"show_activity": True})
        self.assertEqual(feed(self.c, T0, sess("a", "working", T0, detail="editing x.py")).text, "proj-a: editing x.py")
        self.assertEqual(feed(self.c, T0 + 1, sess("a", "thinking", T0 + 1)).text, "proj-a: thinking…")
        self.c.configure({})
        self.assertIsNone(feed(self.c, T0 + 2, sess("a", "working", T0 + 2)).text)


class TestNudges(unittest.TestCase):
    def setUp(self):
        self.c = S.Controller()
        self.c.where = lambda s: "ws3 · " + s.project

    def test_done_reminder_when_elsewhere(self):
        feed(self.c, T0, sess("a", "working", T0))
        d = feed(self.c, T0 + 10, sess("a", "done", T0 + 10, done_at=T0 + 10))
        self.assertEqual(d.state, "done")
        self.assertTrue(d.text.startswith("✓ done: ws3 · proj-a\n(click: open · right-click: dismiss)"))
        self.assertEqual(d.target, "a")
        self.assertEqual([r.key for r in self.c.drain_new_reminders()], ["done:a"])
        self.assertEqual(self.c.drain_new_reminders(), [])

    def test_no_done_reminder_when_user_is_in_session(self):
        self.c.user_is_in = lambda s: s.id == "a"
        feed(self.c, T0, sess("a", "working", T0))
        feed(self.c, T0 + 10, sess("a", "done", T0 + 10, done_at=T0 + 10))
        self.assertEqual(self.c.reminders, [])

    def test_old_files_at_startup_make_no_fanfare(self):
        feed(self.c, T0 + 60, sess("a", "done", T0, done_at=T0))
        self.assertEqual([r.key for r in self.c.reminders], [])
        self.assertEqual(self.c.last_event_at, 0.0)

    def test_new_work_clears_done_reminder(self):
        feed(self.c, T0, sess("a", "done", T0, done_at=T0))
        self.assertEqual(len(self.c.reminders), 1)
        feed(self.c, T0 + 5, sess("a", "thinking", T0 + 5))
        self.assertEqual(self.c.reminders, [])

    def test_waiting_nudge_after_20s_repeats_every_2min_and_clears(self):
        w = sess("a", "waiting", T0, waiting_since=T0, detail="needs your OK")
        feed(self.c, T0, w)
        feed(self.c, T0 + 19, w)
        self.assertEqual(self.c.reminders, [])
        d = feed(self.c, T0 + 21, w)
        self.assertEqual([r.key for r in self.c.reminders], ["wait:a"])
        self.assertTrue(d.text.startswith("⏳ needs your OK: ws3 · proj-a"))
        self.assertEqual(d.state, "waiting")
        self.c.drain_new_reminders()
        feed(self.c, T0 + 100, w)
        self.assertEqual(self.c.drain_new_reminders(), [])       # not yet repeated
        feed(self.c, T0 + 142, w)
        self.assertEqual([r.key for r in self.c.drain_new_reminders()], ["wait:a"])
        feed(self.c, T0 + 150, sess("a", "working", T0 + 150))
        self.assertEqual(self.c.reminders, [])

    def test_waiting_nudge_skipped_while_user_in_session(self):
        self.c.user_is_in = lambda s: True
        w = sess("a", "waiting", T0, waiting_since=T0)
        feed(self.c, T0, w)
        feed(self.c, T0 + 30, w)
        self.assertEqual(self.c.reminders, [])

    def test_idle_nudge_after_3min_once_per_turn(self):
        self.c.user_is_in = lambda s: True   # no done reminder; idle still fires once the user leaves
        done = sess("a", "done", T0, done_at=T0)
        feed(self.c, T0, done)
        self.c.user_is_in = lambda s: False
        feed(self.c, T0 + 179, done)
        self.assertEqual(self.c.reminders, [])
        d = feed(self.c, T0 + 181, done)
        self.assertEqual([r.key for r in self.c.reminders], ["idle:a:%d" % int(T0)])
        self.assertTrue(d.text.startswith("💤 idle 3m: ws3 · proj-a"))
        self.assertEqual(d.state, "remind")
        self.c.clear_reminders()
        feed(self.c, T0 + 400, done)
        self.assertEqual(self.c.reminders, [])               # one nudge per finished turn

    def test_idle_nudge_replaces_done_reminder_and_respects_config(self):
        self.c.configure({"idle_remind_after": 60})
        done = sess("a", "done", T0, done_at=T0)
        feed(self.c, T0, done)
        feed(self.c, T0 + 61, done)
        self.assertEqual([r.key for r in self.c.reminders], ["idle:a:%d" % int(T0)])

    def test_break_nudge_after_50min_streak_and_expires(self):
        for k in range(12):                          # an event every 5 min, T0 .. T0+55 min
            t = T0 + k * 300
            feed(self.c, t, sess("a", "working", t))
            if k < 11:
                self.assertNotIn("break", [r.key for r in self.c.reminders], k)
        self.assertIn("break", [r.key for r in self.c.reminders])
        self.assertEqual(self.c.display(t).state, "working")
        feed(self.c, t + 30, sess("a", "working", t))
        self.assertNotIn("break", [r.key for r in self.c.reminders])   # non-sticky: gone after 25 s

    def test_no_break_when_streak_has_gap(self):
        feed(self.c, T0, sess("a", "working", T0))
        feed(self.c, T0 + 1200, sess("a", "working", T0 + 1200))       # 20 min gap resets the streak
        feed(self.c, T0 + 1200 + 40 * 60, sess("a", "working", T0 + 1200 + 40 * 60))
        self.assertNotIn("break", [r.key for r in self.c.reminders])

    def test_ended_session_drops_reminders(self):
        feed(self.c, T0, sess("a", "done", T0, done_at=T0))
        feed(self.c, T0 + 5, sess("a", "ended", T0 + 5))
        self.assertEqual(self.c.reminders, [])


class TestActions(unittest.TestCase):
    def setUp(self):
        self.c = S.Controller()

    def test_more_counter_and_click_pops_and_targets(self):
        feed(self.c, T0, sess("a", "done", T0, done_at=T0), sess("b", "done", T0, done_at=T0))
        d = self.c.display(T0)
        self.assertIn("(+1 more · click: open · right-click: dismiss)", d.text)
        first = d.target
        self.assertEqual(self.c.bubble_clicked(T0), first)
        self.assertEqual(len(self.c.reminders), 1)
        second = self.c.reminders[0].session_id
        self.assertNotEqual(second, first)
        self.assertEqual(self.c.bot_clicked(T0), second)
        self.assertEqual(self.c.reminders, [])

    def test_click_without_reminder_targets_shown_session(self):
        feed(self.c, T0, sess("a", "working", T0))
        self.assertEqual(self.c.bot_clicked(T0), "a")
        self.assertEqual(S.Controller().bot_clicked(T0), "")

    def test_dismiss_order_reminder_message_status(self):
        self.c.user_is_in = lambda s: True
        feed(self.c, T0, sess("a", "done", T0, done_at=T0))
        self.c.add_reminder(S.Reminder("break", "x", None, False, T0))
        self.assertEqual(self.c.dismiss_top(T0), "reminder:break")
        self.c.say("hello", 5, T0)
        self.assertEqual(self.c.display(T0).text, "hello")
        self.assertEqual(self.c.dismiss_top(T0), "message")
        self.assertEqual(self.c.display(T0).text, "proj-a: done ✓")
        self.assertEqual(self.c.dismiss_top(T0), "status")
        self.assertIsNone(self.c.display(T0).text)
        # a new event in that session shows its line again
        feed(self.c, T0 + 5, sess("a", "done", T0 + 5, done_at=T0 + 5))
        self.assertEqual(self.c.display(T0 + 5).text, "proj-a: done ✓")

    def test_focus_changed_serves_reminders(self):
        feed(self.c, T0, sess("a", "done", T0, done_at=T0), sess("b", "done", T0, done_at=T0))
        self.c.add_reminder(S.Reminder("break", "x", None, False, T0))
        self.c.focus_changed(["a"])
        self.assertEqual(sorted(r.key for r in self.c.reminders), ["break", "done:b"])
        self.c.focus_changed([])
        self.assertEqual(len(self.c.reminders), 2)

    def test_transient_wakes_sleeping_pose(self):
        self.c.say("hi", 4, T0)
        d = self.c.display(T0 + 1)
        self.assertEqual((d.state, d.text), ("idle", "hi"))
        self.assertEqual(self.c.display(T0 + 5).state, "sleep")


class TestPolicy(unittest.TestCase):
    def test_quiet_hours(self):
        self.assertTrue(S.quiet(23))
        self.assertTrue(S.quiet(3))
        self.assertFalse(S.quiet(7))
        self.assertFalse(S.quiet(22))

    def test_sfx(self):
        self.assertTrue(S.sfx_allowed({}, False, 12, None))
        self.assertFalse(S.sfx_allowed({"sfx": "off"}, False, 12, 999))
        self.assertFalse(S.sfx_allowed({}, True, 12, 999))
        self.assertFalse(S.sfx_allowed({}, False, 23, 999))
        self.assertFalse(S.sfx_allowed({"sfx": "away"}, False, 12, 10))
        self.assertTrue(S.sfx_allowed({"sfx": "away"}, False, 12, 61))
        self.assertFalse(S.sfx_allowed({"sfx": "away"}, False, 12, None))
        self.assertEqual(S.sfx_volume({}), 0.35)
        self.assertEqual(S.sfx_volume({"sfx_volume": 3}), 1.0)
        self.assertEqual(S.sfx_volume({"sfx_volume": True}), 0.35)

    def test_voice(self):
        self.assertEqual(S.voice_mode({}), "away")
        self.assertFalse(S.voice_allowed({}, False, 12, 5))
        self.assertTrue(S.voice_allowed({}, False, 12, 120))
        self.assertTrue(S.voice_allowed({"voice": "always"}, False, 12, 0))
        self.assertFalse(S.voice_allowed({"voice": "always"}, False, 6, 0))
        self.assertFalse(S.voice_allowed({"voice": "off"}, False, 12, 999))
        self.assertFalse(S.voice_allowed({"voice": "away"}, False, 12, 999, replies=True))

    def test_spoken_lines_use_project_only(self):
        import random
        p = S.LinePicker(random.Random(1))
        ss = {"a": sess("a", "done", T0, project="my_cool-app")}
        line = S.spoken_line(S.Reminder("done:a", "✓ done", "a", True, T0), ss, p)
        self.assertIn("my cool app", line)
        self.assertIn("your session", S.spoken_line(S.Reminder("wait:z", "", "z", True, T0), ss, p))
        self.assertIsNotNone(S.spoken_line(S.Reminder("break", "", None, False, T0), ss, p))
        self.assertIsNone(S.spoken_line(S.Reminder("other", "", None, False, T0), ss, p))
        a = S.spoken_line(S.Reminder("idle:a:1", "", "a", True, T0), ss, p)
        b = S.spoken_line(S.Reminder("idle:a:1", "", "a", True, T0), ss, p)
        self.assertNotEqual(a, b)                                       # never the same line twice in a row

    def test_plain_and_clean_title(self):
        self.assertEqual(S.plain("✓ done:  my-proj 🎉!"), "done: my-proj !")
        self.assertEqual(S.clean_title("✳ Fix the build"), "Fix the build")
        self.assertEqual(len(S.clean_title("x" * 80)), 42)


if __name__ == "__main__":
    unittest.main()
