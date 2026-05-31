#!/usr/bin/env bash
set -euo pipefail
HERMES_HOME="${HERMES_HOME:-$HOME/.hermes}"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "$HERMES_HOME/scripts/launch-comet-cdp.ps1"
