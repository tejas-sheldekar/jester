#!/bin/bash
# Install the Jester mascot (Linux). Touches Claude Code settings only if you say yes (via `jester hooks install`),
# and never edits your i3 or picom config: it prints the lines you may want instead.
# usage: ./install.sh [--no-systemd] [--hooks|--no-hooks] [--prefix DIR]     (PREFIX env works too; default ~/.local)
set -euo pipefail
cd "$(dirname "$0")"
HERE="$PWD"
SYSTEMD=1; HOOKS=ask; PREFIX="${PREFIX:-$HOME/.local}"
while [ $# -gt 0 ]; do
  case "$1" in
    --no-systemd) SYSTEMD=0 ;;
    --hooks) HOOKS=yes ;;
    --no-hooks) HOOKS=no ;;
    --prefix) PREFIX="${2:?--prefix needs a directory}"; shift ;;
    -h|--help) sed -n '2,4p' "$0"; exit 0 ;;
    *) echo "unknown option: $1"; exit 1 ;;
  esac
  shift
done
BIN="$PREFIX/bin"
SHARE="$PREFIX/share/jester"
UNIT_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
command -v go >/dev/null || { echo "✗ Go is needed to build jester-hook (apt install golang-go)"; exit 1; }
[ -d jester_linux ] || { echo "✗ run this from a clone of the repo (linux/jester_linux not found)"; exit 1; }

mkdir -p "$BIN" "$SHARE/linux" "$HOME/.cache/jester"
chmod 700 "$HOME/.cache/jester"

echo "• building jester-hook"
tmp="$(mktemp "$BIN/.jester-hook.XXXXXX")"
( cd hook && go build -trimpath -ldflags "-s -w" -o "$tmp" . )
chmod 755 "$tmp"; mv -f "$tmp" "$BIN/jester-hook"

echo "• copying the app and bot packs"
rm -rf "$SHARE/linux/jester_linux"
cp -R jester_linux "$SHARE/linux/jester_linux"
find "$SHARE/linux/jester_linux" -name __pycache__ -prune -exec rm -rf {} +
rm -rf "$SHARE/bots"; mkdir -p "$SHARE/bots"
for d in ../packs/*/; do [ -d "$d" ] && cp -R "$d" "$SHARE/bots/"; done

# the command is a copy, not a link into this checkout: it keeps working when the checkout moves or changes branch
install -m 755 jester "$SHARE/linux/jester"
ln -sf "$SHARE/linux/jester" "$BIN/jester"
rm -f "$HOME/.cache/jester/disabled"

if [ "$SYSTEMD" = 1 ]; then
  mkdir -p "$UNIT_DIR"
  sed "s|^WorkingDirectory=.*|WorkingDirectory=$SHARE/linux|" systemd/jester.service > "$UNIT_DIR/jester.service"
  if systemctl --user daemon-reload 2>/dev/null; then
    systemctl --user enable jester.service >/dev/null 2>&1 || echo "! could not enable jester.service"
    if systemctl --user show-environment 2>/dev/null | grep -q '^DISPLAY='; then
      systemctl --user restart jester.service || echo "! could not start jester.service (journalctl --user -u jester.service)"
    else
      echo "! the systemd user session has no DISPLAY yet; add the i3 line below, then log in again or run: jester on"
    fi
  else
    echo "! no systemd user session reachable; unit written to $UNIT_DIR/jester.service but not enabled"
  fi
else
  echo "• --no-systemd: skipped the user unit. Run the app by hand: cd $SHARE/linux && /usr/bin/python3 -m jester_linux"
fi
echo "✓ installed: $BIN/jester-hook, $BIN/jester, $SHARE"
case ":$PATH:" in *":$BIN:"*) ;; *) echo "! $BIN is not on your PATH" ;; esac

cat <<TXT

Optional window-manager setup (nothing below was changed for you).

i3 config, so the user service sees your display, and an optional toggle key:

    exec --no-startup-id systemctl --user import-environment DISPLAY XAUTHORITY && systemctl --user restart jester.service
    bindsym \$mod+Shift+j exec --no-startup-id $BIN/jester toggle

picom config, so the mascot gets no shadow or fade (window class "Jester"). Older picom:

    shadow-exclude = [ "class_g = 'Jester'" ];
    fade-exclude = [ "class_g = 'Jester'" ];

picom v12+ rules (add to your existing rules list; disable animations for it the way your setup names them):

    rules = ( { match = "class_g = 'Jester'"; shadow = false; fade = false; animations = (); } );

TXT

if [ "$HOOKS" = ask ]; then
  if [ -t 0 ]; then
    read -r -p "Add Jester's hooks to your Claude Code settings now? [Y/n] " yn
    case "${yn:-y}" in [Yy]*) HOOKS=yes ;; *) HOOKS=no ;; esac
  else
    echo "Next: jester hooks install   (adds the Claude Code hooks; see linux/README.md, section Hooks)"
    HOOKS=skip
  fi
fi
case "$HOOKS" in
  yes) "$BIN/jester" hooks install ;;
  no) echo "Later: jester hooks install" ;;
esac
echo "Try it: jester demo"
