#!/bin/bash
# Remove the Jester mascot (Linux). Your cache and config stay unless you pass --purge.
# usage: ./uninstall.sh [--no-systemd] [--hooks|--no-hooks] [--purge] [--prefix DIR]     (PREFIX env works too)
set -uo pipefail
SYSTEMD=1; HOOKS=ask; PURGE=0; PREFIX="${PREFIX:-$HOME/.local}"
while [ $# -gt 0 ]; do
  case "$1" in
    --no-systemd) SYSTEMD=0 ;;
    --hooks) HOOKS=yes ;;
    --no-hooks) HOOKS=no ;;
    --purge) PURGE=1 ;;
    --prefix) PREFIX="${2:?--prefix needs a directory}"; shift ;;
    -h|--help) sed -n '2,4p' "$0"; exit 0 ;;
    *) echo "unknown option: $1"; exit 1 ;;
  esac
  shift
done
BIN="$PREFIX/bin"
SHARE="$PREFIX/share/jester"
UNIT_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"

if [ "$HOOKS" = ask ] && [ -t 0 ] && [ -x "$BIN/jester" ]; then
  read -r -p "Remove Jester's hooks from your Claude Code settings? [Y/n] " yn
  case "${yn:-y}" in [Yy]*) HOOKS=yes ;; *) HOOKS=no ;; esac
fi
[ "$HOOKS" = yes ] && [ -x "$BIN/jester" ] && "$BIN/jester" hooks uninstall
[ "$HOOKS" = ask ] && echo "Claude Code hooks left alone; remove them with: jester hooks uninstall (before this script, or edit settings.json)"

if [ "$SYSTEMD" = 1 ] && [ -f "$UNIT_DIR/jester.service" ]; then
  systemctl --user disable --now jester.service >/dev/null 2>&1
  rm -f "$UNIT_DIR/jester.service"
  systemctl --user daemon-reload 2>/dev/null
  echo "• removed jester.service"
fi
rm -f "$BIN/jester-hook" "$BIN/jester"
rm -rf "$SHARE"
echo "✓ removed $BIN/jester, $BIN/jester-hook and $SHARE"
if [ "$PURGE" = 1 ]; then
  rm -rf "$HOME/.cache/jester" "$HOME/.config/jester"
  echo "✓ removed ~/.cache/jester and ~/.config/jester"
else
  echo "Kept ~/.cache/jester and ~/.config/jester (use --purge to delete). Remove the i3/picom lines you added by hand."
fi
