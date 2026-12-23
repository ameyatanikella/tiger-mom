#!/bin/bash
# Installs (or updates) Tiger Mom for the current user. No admin password needed.
#   curl -fsSL https://raw.githubusercontent.com/ameyatanikella/tiger-mom/main/install.sh | bash
# or, from a downloaded copy:  bash install.sh
set -euo pipefail

main() {
  REPO="ameyatanikella/tiger-mom"
  TM="${TIGERMOM_HOME:-$HOME/.tiger-mom}"
  LABEL="app.tigermom.agent"
  PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
  PYTHON_VERSION="3.13"

  [ "$(uname)" = "Darwin" ] || { echo "Tiger Mom only runs on a Mac."; exit 1; }
  [ "$(sw_vers -productVersion | cut -d. -f1)" -ge 13 ] || { echo "Tiger Mom needs macOS 13 or newer."; exit 1; }
  [ "$(id -u)" != 0 ] || { echo "Run this as yourself, without sudo."; exit 1; }

  TMP="$(mktemp -d)"
  trap 'rm -rf "$TMP"' EXIT

  # The files: next to this script if you downloaded them, otherwise from GitHub
  SRC=""
  if [ -n "${BASH_SOURCE[0]:-}" ] && [ -f "$(dirname "${BASH_SOURCE[0]}")/tigermom.py" ]; then
    SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
  else
    echo "Downloading Tiger Mom..."
    curl -fsSL "https://github.com/$REPO/archive/refs/heads/main.tar.gz" | tar -xz -C "$TMP" --strip-components 1
    SRC="$TMP"
  fi

  mkdir -p "$TM/reports" "$TM/benchmarks"
  chmod 700 "$TM"

  # Her own Python, kept in her folder, so nothing else on this Mac changes
  UV="$(command -v uv || true)"
  if [ -z "$UV" ]; then
    UV="$TM/bin/uv"
    if [ ! -x "$UV" ]; then
      echo "Getting uv (it sets up Python)..."
      curl -fsSL https://astral.sh/uv/install.sh | env UV_UNMANAGED_INSTALL="$TM/bin" sh >/dev/null 2>&1
    fi
  fi
  echo "Setting up Python (about a minute the first time)..."
  export UV_PYTHON_INSTALL_DIR="$TM/python" UV_PYTHON_INSTALL_BIN=0 UV_CACHE_DIR="$TMP/uv-cache"  # nothing left behind
  [ -x "$TM/venv/bin/python" ] || "$UV" venv -q --python "$PYTHON_VERSION" --python-preference only-managed "$TM/venv"
  "$UV" pip install -q --python "$TM/venv/bin/python" -r "$SRC/requirements.txt"

  cp "$SRC/tigermom.py" "$SRC/setup.html" "$SRC/blocked.html" "$SRC/celebrate.html" \
     "$SRC/uninstall.sh" "$SRC/deadlines.example.json" "$TM/"

  if [ -n "${TIGERMOM_FILES_ONLY:-}" ]; then  # for testing: no command, no background service
    echo "Files are in $TM"; return
  fi

  mkdir -p "$HOME/.local/bin" "$HOME/Applications" "$HOME/Library/LaunchAgents"
  cat > "$HOME/.local/bin/tiger-mom" <<SH
#!/bin/bash
exec "$TM/venv/bin/python" "$TM/tigermom.py" "\$@"
SH
  chmod +x "$HOME/.local/bin/tiger-mom"

  # "Open Tiger Mom" in Spotlight: brings her back after Quit
  rm -rf "$HOME/Applications/Open Tiger Mom.app"
  osacompile -o "$HOME/Applications/Open Tiger Mom.app" \
    -e "display notification (do shell script \"'$HOME/.local/bin/tiger-mom' start\") with title \"Tiger Mom\""

  cat > "$PLIST" <<XML
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key><array>
    <string>$TM/venv/bin/python</string><string>$TM/tigermom.py</string><string>run</string>
  </array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ProcessType</key><string>Interactive</string>
  <key>StandardOutPath</key><string>$TM/tigermom.log</string>
  <key>StandardErrorPath</key><string>$TM/tigermom.log</string>
</dict></plist>
XML

  launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
  for i in 1 2 3 4 5 6 7 8 9 10; do  # the old one can take a few seconds to stop
    launchctl bootstrap "gui/$(id -u)" "$PLIST" 2>/dev/null && break
    [ "$i" = 10 ] && { echo "Couldn't start her. Run this installer again."; exit 1; }
    sleep 1
  done

  echo
  echo "Tiger Mom is installed. Look for the tiger in your menu bar."
  echo "The first time, a settings page opens in your browser. She does nothing until you've filled it in."
  echo "To remove her: bash ~/.tiger-mom/uninstall.sh"
}

main "$@"  # everything is inside main, so a download that stops halfway runs nothing
