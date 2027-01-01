#!/bin/sh
# Installs Jarvis for this user, or updates it. Nothing is installed system-wide.
#   sh install.sh             install or update
#   sh install.sh --remove    take everything away again
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"
HOME_DIR="$HOME/Library/Application Support/Jarvis"
APP="$HOME/Applications/Jarvis.app"
say() { printf '\n\033[1m%s\033[0m\n' "$1"; }

if [ "$1" = "--remove" ]; then
  osascript -e 'tell application id "app.jarvis.assistant" to quit' 2>/dev/null || true
  rm -rf "$APP" "$HOME_DIR"
  say "Jarvis is gone, along with his settings, memories and your voiceprint."
  exit 0
fi

[ "$(uname -s)" = Darwin ] && [ "$(uname -m)" = arm64 ] || { echo "Jarvis needs a Mac with Apple silicon."; exit 1; }
[ "$(sw_vers -productVersion | cut -d. -f1)" -ge 14 ] || { echo "Jarvis needs macOS 14 or later."; exit 1; }
command -v swiftc >/dev/null 2>&1 || { echo "First install Apple's command line tools: xcode-select --install"; exit 1; }
if ! command -v claude >/dev/null 2>&1 && [ ! -x "$HOME/.local/bin/claude" ]; then
  echo "Jarvis thinks with Claude. Install Claude Code from https://claude.com/claude-code, run 'claude' once to sign in, then run this again."
  exit 1
fi
if ! command -v uv >/dev/null 2>&1; then
  echo "Jarvis uses uv to set up Python. Install it from https://docs.astral.sh/uv, then run this again."
  exit 1
fi

osascript -e 'if application id "app.jarvis.assistant" is running then tell application id "app.jarvis.assistant" to quit' 2>/dev/null || true
mkdir -p "$HOME_DIR/models"
chmod 700 "$HOME_DIR"

say "1 of 3  Setting up Python"
[ -x "$HOME_DIR/venv/bin/python" ] || uv venv -q --python 3.13 "$HOME_DIR/venv"
uv pip install -q --python "$HOME_DIR/venv/bin/python" -r "$HERE/requirements.txt"

say "2 of 3  Fetching the speech models (about 680 MB, once)"
"$HOME_DIR/venv/bin/python" "$HERE/core/fetch.py" "$HOME_DIR/models"

say "3 of 3  Building the app"
rm -rf "$HOME_DIR/core"
cp -R "$HERE/core" "$HOME_DIR/core"
sh "$HERE/app/build.sh" "$APP" >/dev/null

if [ "$1" != "--quiet" ]; then open "$APP"; fi
say "Done. Jarvis is in the Applications folder inside your home folder. His window shows what's left to set up."
