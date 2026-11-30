"""Window resolution for click-to-focus (no X server or i3 needed: the tree and pid search are faked)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from jester_linux import i3  # noqa: E402

TREE = {
    "type": "root", "nodes": [{
        "type": "output", "name": "OUT-1", "nodes": [{
            "type": "con", "nodes": [{
                "type": "workspace", "name": "2", "nodes": [
                    {"type": "con", "window": 101, "name": "✳ fix tests", "focused": True,
                     "window_properties": {"class": "Term"}, "rect": {"x": 0, "y": 0, "width": 800, "height": 600}},
                    {"type": "con", "window": 102, "name": "my-proj: claude",
                     "window_properties": {"class": "Term"}, "rect": {"x": 800, "y": 0, "width": 800, "height": 600}},
                ],
                "floating_nodes": [{"type": "floating_con", "nodes": [
                    {"type": "con", "window": 103, "name": "float", "rect": {"x": 5, "y": 5, "width": 10, "height": 10}}]}],
            }]}]}]}


class TestTree(unittest.TestCase):
    def test_parse(self):
        wins = i3.parse_tree(TREE)
        self.assertEqual(sorted(wins), [101, 102, 103])
        self.assertEqual(wins[101].workspace, "2")
        self.assertTrue(wins[101].focused)
        self.assertEqual(wins[103].workspace, "2")
        self.assertEqual(wins[102].rect, (800, 0, 800, 600))
        self.assertEqual(i3.parse_tree({}), {})


class TestResolver(unittest.TestCase):
    def setUp(self):
        self.tree = i3.parse_tree(TREE)
        self.calls = []
        self.pids = {500: [101, 102, 999], 600: [7777], 700: [101]}
        self.t = 0.0

        def search(pid):
            self.calls.append(pid)
            return self.pids.get(pid, [])
        self.r = i3.Resolver(search=search, ttl=10, clock=lambda: self.t)

    def test_window_id_wins_when_in_tree(self):
        self.assertEqual(self.r.resolve({"window_id": 102, "ancestors": [700]}, self.tree), 102)
        self.assertEqual(self.calls, [])

    def test_ancestors_nearest_first_filtered_to_tree(self):
        self.assertEqual(self.r.resolve({"window_id": 5, "ancestors": [600, 700]}, self.tree), 101)
        self.assertEqual(self.calls, [600, 700])

    def test_shared_pid_prefers_title_with_project(self):
        self.assertEqual(self.r.resolve({"project": "my-proj", "ancestors": [500]}, self.tree), 102)
        self.assertEqual(self.r.resolve({"project": "zzz", "ancestors": [500]}, self.tree), 101)

    def test_focus_hint_picks_among_shared_pid_windows(self):
        raw = {"project": "zzz", "ancestors": [500]}
        self.assertEqual(self.r.resolve(raw, self.tree, hint=102), 102)
        self.assertEqual(self.r.resolve(raw, self.tree, hint=103), 101)   # hint not owned by the pid: ignored
        self.assertEqual(self.r.resolve(raw, self.tree, hint=0), 101)

    def test_focus_hint_alone_when_pid_chain_has_no_window(self):
        self.assertEqual(self.r.resolve({"ancestors": [600]}, self.tree, hint=103), 103)   # e.g. a tmux server
        self.assertEqual(self.r.resolve({"ancestors": [600]}, self.tree, hint=4242), 0)    # window gone
        self.assertEqual(self.r.resolve({"window_id": 101}, self.tree, hint=102), 101)    # $WINDOWID still wins

    def test_sure_vs_guess(self):
        self.assertEqual(self.r.resolve_ex({"ancestors": [500]}, self.tree), (101, False))          # shared pid
        self.assertEqual(self.r.resolve_ex({"ancestors": [500]}, self.tree, hint=102), (102, True))
        self.assertEqual(self.r.resolve_ex({"project": "my-proj", "ancestors": [500]}, self.tree), (102, True))
        self.assertEqual(self.r.resolve_ex({"ancestors": [700]}, self.tree), (101, True))           # one window
        self.assertEqual(self.r.resolve_ex({"window_id": 103}, self.tree), (103, True))
        self.assertEqual(self.r.resolve_ex({"ancestors": [600]}, self.tree), (0, False))

    def test_cache_and_ttl(self):
        self.r.resolve({"ancestors": [700]}, self.tree)
        self.r.resolve({"ancestors": [700]}, self.tree)
        self.assertEqual(self.calls, [700])
        self.t = 11
        self.r.resolve({"ancestors": [700]}, self.tree)
        self.assertEqual(self.calls, [700, 700])

    def test_unknown(self):
        self.assertEqual(self.r.resolve({"ancestors": ["x", True, 1, 0]}, self.tree), 0)
        self.assertEqual(self.r.resolve({}, self.tree), 0)
        self.assertEqual(self.calls, [])

    def test_commands(self):
        self.assertEqual(i3.focus_command(123), ["i3-msg", "[id=123] focus"])
        self.assertEqual(i3.warp_command(9, (0, 0, 800, 600)), ["xdotool", "mousemove", "--window", "9", "400", "300"])
        self.assertFalse(i3.focus(0))
        self.assertEqual(list(i3.sessions_in_window({"a": 5, "b": 6, "c": 5, "d": 0}, 5)), ["a", "c"])

    def test_locked_hint(self):
        self.assertTrue(i3.parse_locked_hint("LockedHint=yes\n"))
        self.assertFalse(i3.parse_locked_hint("LockedHint=no\n"))


if __name__ == "__main__":
    unittest.main()
