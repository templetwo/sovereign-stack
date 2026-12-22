#!/bin/bash
#
# Starts the owner's named Cloudflare tunnel in the foreground. The launchd job
# com.templetwo.cloudflared-tunnel runs this; it can also be run by hand in a
# terminal. Starting it puts your Stack on the internet.
#
#   scripts/start_tunnel.sh [<full path of cloudflared>]
#
# launchd's own PATH does not hold the folder Homebrew installs into, so the
# startup file gives the full path. In a terminal it can be left out.
#
# The shared helper looks at both ports first: each must already be held by your
# own Stack and bridge, because the tunnel puts whatever holds them on the
# internet. If not, this says why and starts nothing; launchd tries again by
# itself, so at login the tunnel follows the other two. cloudflared is given HOME
# and PATH and nothing else.

set -euo pipefail
umask 077

if [ -n "${1:-}" ]; then
    if [ "$(basename "$1")" != cloudflared ] || [ ! -x "$1" ]; then
        echo "The tunnel was not started: this is not a cloudflared program: $1" >&2
        exit 1
    fi
    # Last, not first: nothing in that folder may stand in for the system's own
    # lsof and ps, which the port check uses.
    PATH="$PATH:$(cd "$(dirname "$1")" && pwd)"
fi

cd "$(dirname "${BASH_SOURCE[0]}")/.."

# shellcheck source=scripts/services.sh
. scripts/services.sh

if ! command -v cloudflared > /dev/null 2>&1; then
    echo "The tunnel was not started: cloudflared was not found." >&2
    exit 1
fi
if [ -z "$(tunnel_name)" ]; then
    echo "The tunnel was not started: no tunnel is named in $TUNNEL_CONFIG" >&2
    echo "docs/START_YOUR_OWN.md, step 9, sets one up." >&2
    exit 1
fi

start_tunnel in-foreground || exit 1
