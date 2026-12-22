#!/bin/bash
#
# Starts the bridge (bridge/bridge.py, port 8100) with the owner's settings
# loaded, in the foreground. The launchd job com.templetwo.sovereign-bridge runs
# this; it can also be run by hand in a terminal.
#
# The bridge sends the key to the Stack's port, so both ports are looked at first,
# before the settings are loaded. In doubt, this says why and starts nothing;
# launchd tries again by itself.

set -euo pipefail
umask 077

cd "$(dirname "${BASH_SOURCE[0]}")/.."
REPO="$PWD"

# shellcheck source=scripts/services.sh
. scripts/services.sh
load_settings_for_a_start || exit 1

cd bridge
exec "$REPO/venv/bin/python" "$REPO/bridge/bridge.py"
