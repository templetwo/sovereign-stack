#!/bin/bash
#
# Starts the Stack (sovereign-sse, port 3434) with the owner's settings loaded,
# in the foreground. The launchd job com.templetwo.sovereign-sse runs this; it can
# also be run by hand in a terminal.
#
# The Stack reads its settings from its environment only, so the settings file is
# loaded here first. If the file is missing, open to other users, or has no key,
# this says so and does not start the Stack: without a key it would refuse
# everyone while still looking healthy.
#
# The Stack sends the key to the bridge's port, so both ports are looked at first,
# before the settings are loaded. In doubt, this says why and starts nothing;
# launchd tries again by itself.

set -euo pipefail
umask 077

cd "$(dirname "${BASH_SOURCE[0]}")/.."

# shellcheck source=scripts/services.sh
. scripts/services.sh
load_settings_for_a_start || exit 1

exec "$PWD/venv/bin/sovereign-sse"
