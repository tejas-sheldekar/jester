import os
import subprocess
import sys
import time


def wait_for_display(limit: float = 180.0) -> bool:
    """Started by systemd at login, this can run before the desktop session has told the user manager its display.

    Wait for DISPLAY to show up there (window managers such as i3 import it from their config) and adopt it.
    """
    if os.environ.get("DISPLAY"):
        return True
    end = time.monotonic() + limit
    while time.monotonic() < end:
        try:
            out = subprocess.run(["systemctl", "--user", "show-environment"], capture_output=True, text=True,
                                 timeout=5).stdout
        except (OSError, subprocess.SubprocessError):
            return False
        env = dict(line.split("=", 1) for line in out.splitlines() if "=" in line)
        if env.get("DISPLAY"):
            for key in ("DISPLAY", "XAUTHORITY"):
                if env.get(key):
                    os.environ[key] = env[key]
            return True
        time.sleep(2)
    return False


if not wait_for_display():
    print("jester: no X display in this session; not starting", file=sys.stderr)
    sys.exit(0)

from .app import main  # noqa: E402  (GTK reads DISPLAY when it is imported)

sys.exit(main())
