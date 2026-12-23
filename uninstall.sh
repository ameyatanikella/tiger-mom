#!/bin/bash
# Removes Tiger Mom. Keeps your data (~/.tiger-mom) unless you add --all.
set -u
TM="$HOME/.tiger-mom"
LABEL="app.tigermom.agent"
launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null
rm -f "$HOME/Library/LaunchAgents/$LABEL.plist" "$HOME/.local/bin/tiger-mom"
rm -rf "$HOME/Applications/Open Tiger Mom.app"
if [ "${1:-}" = "--all" ]; then
  rm -rf "$TM"
  echo "Tiger Mom and everything she knew are gone."
else
  echo "Tiger Mom is gone. Your data is still in $TM (run again with --all to delete it)."
fi
echo "Ollama and its models are separate. Remove the model with: ollama rm qwen3.5:4b-q4_K_M"
