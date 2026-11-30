"""Tests for linux/jester (bash CLI) and install.sh/uninstall.sh, run against a temporary HOME. Never touches the real one."""
import json
import os
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

LINUX = Path(__file__).resolve().parent.parent
JESTER = LINUX / "jester"


class CliCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.claude = self.tmp / "claude"
        self.calls = self.tmp / "systemctl.log"
        fake = self.tmp / "systemctl"
        fake.write_text(f'#!/bin/sh\necho "$@" >> "{self.calls}"\n[ "$2" = is-active ] && echo active\nexit 0\n')
        fake.chmod(0o755)
        self.env = {
            "PATH": os.environ["PATH"], "HOME": str(self.home), "CLAUDE_CONFIG_DIR": str(self.claude),
            "JESTER_HOOK": "/usr/local/bin/jester-hook", "JESTER_SYSTEMCTL": str(fake),
        }

    def jester(self, *args, extra=None, stdin=None):
        env = dict(self.env, **(extra or {}))
        return subprocess.run([str(JESTER), *args], env=env, capture_output=True, text=True, input=stdin, timeout=60)

    def config(self):
        return json.loads((self.home / ".config/jester/config.json").read_text())

    def install_unit(self):
        d = self.home / ".config/systemd/user"
        d.mkdir(parents=True)
        (d / "jester.service").write_text("[Service]\n")


class TestHooks(CliCase):
    def status(self):
        return self.jester("hooks", "status").stdout

    def test_install_idempotent_and_uninstall(self):
        self.assertIn("0/8", self.status())
        self.assertIn("added Jester hooks for 8 events", self.jester("hooks", "install").stdout)
        self.assertIn("8/8", self.status())
        self.assertIn("nothing to change", self.jester("hooks", "install").stdout)
        self.assertIn("removed Jester hooks", self.jester("hooks", "uninstall").stdout)
        self.assertIn("0/8", self.status())
        self.assertIn("nothing to change", self.jester("hooks", "uninstall").stdout)

    def test_appends_and_backs_up(self):
        self.claude.mkdir()
        p = self.claude / "settings.json"
        mine = {"model": "x", "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "/bin/mine"}]}]}}
        p.write_text(json.dumps(mine))
        out = self.jester("hooks", "install").stdout
        self.assertIn("backup:", out)
        self.assertEqual(len(list(self.claude.glob("settings.json.bak-*"))), 1)
        data = json.loads(p.read_text())
        self.assertEqual(data["model"], "x")
        self.assertEqual(data["hooks"]["Stop"][0], mine["hooks"]["Stop"][0])
        self.assertEqual(len(data["hooks"]["Stop"]), 2)
        self.assertEqual(data["hooks"]["PreToolUse"][0]["matcher"], "*")
        self.jester("hooks", "uninstall")
        self.assertEqual(json.loads(p.read_text()), mine)

    def test_invalid_json_untouched(self):
        self.claude.mkdir()
        p = self.claude / "settings.json"
        p.write_text("{nope")
        r = self.jester("hooks", "install")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(p.read_text(), "{nope")


class TestConfigCommands(CliCase):
    def test_size(self):
        for arg, want in [("small", 0.75), ("medium", 1.0), ("large", 1.4), ("9", 2.5), ("0.1", 0.5), ("1.25", 1.25)]:
            self.assertEqual(self.jester("size", arg).returncode, 0, arg)
            self.assertEqual(self.config()["size"], want, arg)
        self.assertIsInstance(self.config()["size"], float)
        self.assertNotEqual(self.jester("size", "huge").returncode, 0)
        self.assertNotEqual(self.jester("size", "-3").returncode, 0)

    def test_hide_show_toggle(self):
        self.jester("hide")
        self.assertIs(self.config()["hidden"], True)
        self.jester("show")
        self.assertIs(self.config()["hidden"], False)
        self.jester("toggle")
        self.assertIs(self.config()["hidden"], True)
        self.jester("toggle")
        self.assertIs(self.config()["hidden"], False)

    def test_keeps_other_keys_and_refuses_corrupt(self):
        (self.home / ".config/jester").mkdir(parents=True)
        cfg = self.home / ".config/jester/config.json"
        cfg.write_text('{"bot": "pixel", "x": 1}')
        self.jester("voice", "always")
        self.assertEqual(self.config(), {"bot": "pixel", "x": 1, "voice": "always"})
        self.assertIn("voice: always", self.jester("voice", "status").stdout)
        cfg.write_text("{broken")
        self.assertNotEqual(self.jester("hide").returncode, 0)
        self.assertEqual(cfg.read_text(), "{broken")

    def test_bot_and_voice_validation(self):
        self.jester("bot", "pixel")
        self.assertEqual(self.config()["bot"], "pixel")
        self.assertNotEqual(self.jester("voice", "loud").returncode, 0)
        self.assertNotEqual(self.jester("bot").returncode, 0)
        self.assertNotEqual(self.jester("frobnicate").returncode, 0)


class TestService(CliCase):
    def test_not_installed_message(self):
        r = self.jester("on")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("not installed", r.stdout)
        self.assertFalse(self.calls.exists())
        self.assertIn("not installed", self.jester("status").stdout)

    def test_on_off(self):
        self.install_unit()
        (self.home / ".cache/jester").mkdir(parents=True)
        (self.home / ".cache/jester/disabled").write_text("")
        self.assertIn("jester: on", self.jester("on").stdout)
        self.assertFalse((self.home / ".cache/jester/disabled").exists())
        self.jester("off")
        self.assertTrue((self.home / ".cache/jester/disabled").exists())
        log = self.calls.read_text()
        self.assertIn("--user start jester.service", log)
        self.assertIn("--user stop jester.service", log)
        self.assertIn("hooks: disabled", self.jester("status").stdout)


class TestNotesAndHub(CliCase):
    def test_add(self):
        r = self.jester("add", "buy milk")
        self.assertIn("queued", r.stdout)
        (f,) = (self.home / ".cache/jester/outbox").glob("*.json")
        self.assertEqual(json.loads(f.read_text())["text"], "buy milk")
        self.assertEqual(stat.S_IMODE(f.stat().st_mode), 0o600)
        self.assertNotEqual(self.jester("add").returncode, 0)

    def test_hub_file_token_never_on_argv(self):
        # no secret-tool on this PATH: token falls back to a 0600 file
        bindir = self.tmp / "bin"
        bindir.mkdir()
        for tool in ("python3", "bash", "ls", "grep", "mkdir", "rm", "chmod", "umask", "sh"):
            p = shutil.which(tool)
            if p:
                (bindir / tool).symlink_to(p)
        r = self.jester("hub", "setup", "https://hub.example.com/", extra={"PATH": str(bindir)}, stdin="s3cret\n")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(json.loads((self.home / ".config/jester/hub.json").read_text()), {"url": "https://hub.example.com"})
        tok = self.home / ".config/jester/token"
        self.assertEqual(tok.read_text().strip(), "s3cret")
        self.assertEqual(stat.S_IMODE(tok.stat().st_mode), 0o600)
        self.assertNotIn("s3cret", r.stdout + r.stderr)
        self.jester("hub", "forget", extra={"PATH": str(bindir)})
        self.assertFalse(tok.exists())
        self.assertFalse((self.home / ".config/jester/hub.json").exists())

    def test_hub_status_unset(self):
        self.assertIn("not set up", self.jester("hub", "status").stdout)


class TestDemo(CliCase):
    def test_demo_with_fake_hook(self):
        hook = self.tmp / "hook"
        log = self.tmp / "events.log"
        hook.write_text(f'#!/bin/sh\ncat >> "{log}"; echo >> "{log}"; echo "$1" >> "{log}.names"\n')
        hook.chmod(0o755)
        r = self.jester("demo", extra={"JESTER_HOOK": str(hook), "JESTER_DEMO_PAUSE": "0"})
        self.assertEqual(r.returncode, 0, r.stderr)
        names = Path(str(log) + ".names").read_text().split()
        self.assertEqual(names, ["SessionStart", "UserPromptSubmit", "PreToolUse", "PreToolUse", "Notification",
                                 "PostToolUseFailure", "Stop", "SessionEnd"])

    def test_demo_missing_hook(self):
        r = self.jester("demo", extra={"JESTER_HOOK": str(self.tmp / "nope")})
        self.assertNotEqual(r.returncode, 0)


@unittest.skipUnless(shutil.which("go"), "go not installed")
class TestInstall(CliCase):
    def run_script(self, name, *args):
        env = dict(self.env, GOCACHE=str(self.tmp / "gocache"))
        env["PATH"] = os.environ["PATH"]
        return subprocess.run([str(LINUX / name), *args], env=env, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=300)

    def test_install_and_uninstall(self):
        r = self.run_script("install.sh", "--no-systemd", "--no-hooks")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        b = self.home / ".local/bin"
        self.assertTrue(os.access(b / "jester-hook", os.X_OK))
        self.assertTrue((b / "jester").is_symlink())
        self.assertTrue((self.home / ".local/share/jester/linux/jester_linux/__init__.py").exists())
        self.assertTrue((self.home / ".local/share/jester/bots").is_dir())
        self.assertFalse((self.home / ".config/systemd").exists())
        self.assertIn("exec --no-startup-id", r.stdout)
        self.assertIn("class_g = 'Jester'", r.stdout)
        # the installed CLI finds the installed hook and works end to end
        env = {k: v for k, v in self.env.items() if k != "JESTER_HOOK"}
        run = lambda *a: subprocess.run([str(b / "jester"), *a], env=env, capture_output=True, text=True)
        self.assertIn("added Jester hooks", run("hooks", "install").stdout)
        self.assertIn(str(b / "jester-hook") + " Stop", (self.claude / "settings.json").read_text())
        r = self.run_script("uninstall.sh", "--no-systemd", "--hooks")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse((b / "jester-hook").exists())
        self.assertFalse((self.home / ".local/share/jester").exists())
        self.assertNotIn("jester-hook", (self.claude / "settings.json").read_text())

    def test_prefix_and_unit(self):
        pre = self.tmp / "pfx"
        sd = self.tmp / "sd"
        sd.mkdir()
        (sd / "systemctl").write_text(f'#!/bin/sh\necho "$@" >> "{self.calls}"\n[ "$2" = show-environment ] && echo DISPLAY=:0\nexit 0\n')
        (sd / "systemctl").chmod(0o755)
        env = dict(self.env, GOCACHE=str(self.tmp / "gocache"), PATH=f"{sd}:{os.environ['PATH']}")
        r = subprocess.run([str(LINUX / "install.sh"), "--prefix", str(pre), "--no-hooks"], env=env, capture_output=True,
                           text=True, stdin=subprocess.DEVNULL, timeout=300)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue((pre / "bin/jester-hook").exists())
        unit = (self.home / ".config/systemd/user/jester.service").read_text()
        self.assertIn(f"WorkingDirectory={pre}/share/jester/linux", unit)
        self.assertIn("ExecStart=/usr/bin/python3 -m jester_linux", unit)
        log = self.calls.read_text()
        self.assertIn("--user enable jester.service", log)
        self.assertIn("--user restart jester.service", log)
        self.assertFalse((self.home / ".local/bin").exists())


class TestSyntax(unittest.TestCase):
    def test_bash_syntax(self):
        for f in ("jester", "install.sh", "uninstall.sh"):
            r = subprocess.run(["bash", "-n", str(LINUX / f)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == "__main__":
    unittest.main()
