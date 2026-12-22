#!/bin/bash
#
# Sovereign Stack: start it, and say honestly what is running.
#
#   ./start_always_on.sh
#
# Starts the Stack (port 3434) and the bridge (port 8100), each only if nothing
# is listening there yet, with the owner's settings loaded. It never stops
# what was already running. If a named Cloudflare tunnel is set up it offers to start that too;
# if not, it prints the steps and the exact config, and writes nothing under
# ~/.cloudflared itself.
#
# Rewritten 2026-12-22. The earlier script started the Stack without its key,
# never started the bridge, and offered a quick tunnel, which cannot carry the
# Stack: Cloudflare's own page says quick tunnels do not support Server-Sent
# Events and are for testing and development.

set -euo pipefail

# Before anything is created or started: what this script and the services make
# is for this user only.
umask 077

cd "$(dirname "${BASH_SOURCE[0]}")"
REPO="$PWD"

# START_WAIT_SECONDS. How long to wait for a service to answer after starting it.
#   Set by the builder of the 2026-12-22 rewrite. Why: the old script slept two
#   seconds and then called the start a failure. Measured from: not measured on
#   a new machine; a round figure meant to be longer than a slow first start.
#   When reached: the script says the service did not answer, names its log,
#   stops what this run started, and ends with an error.
START_WAIT_SECONDS=30

echo "Sovereign Stack: start"
echo ""
echo "To use your Stack only on this Mac, you need nothing more than this script."
echo "To reach it from your phone or from a cloud AI, you also need all three of:"
echo "  1. the cloudflared program (on a Mac: brew install cloudflared)"
echo "  2. a Cloudflare account (the free one is enough)"
echo "  3. a domain name of your own that you have added to that Cloudflare account"
echo "The guide: docs/START_YOUR_OWN.md, the step \"Reach it from anywhere\"."
echo ""

# ── What must be there before anything starts ───────────────────────────────

if [ ! -x venv/bin/sovereign-sse ] || [ ! -x venv/bin/python ]; then
    echo "The Stack is not installed in this folder yet. Run ./setup.sh first."
    exit 1
fi
if ! venv/bin/python -c 'import tomllib, fastapi' > /dev/null 2>&1; then
    echo "The bridge cannot start here: it needs Python 3.11 or later and the"
    echo "packages setup.sh installs. Nothing was started."
    exit 1
fi
for tool in lsof curl ps; do
    if ! command -v "$tool" > /dev/null 2>&1; then
        echo "This script needs $tool and did not find it. Nothing was started."
        exit 1
    fi
done

# shellcheck source=scripts/services.sh
. "$REPO/scripts/services.sh"
# Both ports and the settings are checked here, before anything is started. The
# settings are loaded again for each of the two services and for nothing else: no
# other program this script runs is given them.
if ! (load_settings_for_a_start); then
    echo "Nothing was started. Your key was NOT sent anywhere."
    exit 1
fi
echo "Settings loaded from $OWNER_SETTINGS_FILE (values are never shown)."

prepare_logs

# ── The two services ────────────────────────────────────────────────────────

answers() { # answers <url> <text the answer must contain>
    local body
    body="$(local_curl "$1" 2> /dev/null)" || return 1
    [[ "$body" =~ $2 ]]
}

wait_for() { # wait_for <url> <text>
    local tries=0
    until answers "$1" "$2"; do
        tries=$((tries + 1))
        [ "$tries" -ge "$START_WAIT_SECONDS" ] && return 1
        sleep 1
    done
}

STACK_ANSWER='sovereign-stack-sse'
BRIDGE_ANSWER='"source_commit"|"tools_summary"|"stack_time"'
STACK_PID=""
BRIDGE_PID=""
STARTED_TUNNEL_PID=""

# Ends the script after a failed check. What this run started is stopped, and
# only that: never a process that was already running. A Stack that holds the key
# must not be left beside a port that is in doubt.
stop_and_exit() { # stop_and_exit <why>
    local name pid
    for name in tunnel bridge Stack; do
        case "$name" in
            tunnel) pid="$STARTED_TUNNEL_PID" ;;
            bridge) pid="$BRIDGE_PID" ;;
            Stack) pid="$STACK_PID" ;;
        esac
        # `jobs -rp` lists only this script's own children that still run, so a
        # number that has passed to some other process is never signalled.
        if [ -n "$pid" ] && jobs -rp | grep -qx "$pid"; then
            if kill "$pid" 2> /dev/null; then
                echo "Stopped the $name that this run had started (PID $pid), because $1."
            else
                echo "Could not stop the $name that this run had started (PID $pid). Stop it yourself."
            fi
        fi
    done
    exit 1
}

confirm_port() { # confirm_port <port> <pid or empty> <name> <program>
    expected_listener "$1" "$2" "$4" && return 0
    echo "Port $1 is held by something this script cannot confirm is your $3, so your"
    echo "key was NOT sent there and the check that uses it was skipped."
    echo "See what holds the port:  sudo lsof -nP -iTCP:$1 -sTCP:LISTEN"
    stop_and_exit "port $1 could not be confirmed to be your $3"
}

echo ""
if listening 3434; then
    echo "Port 3434: your Stack is already running. Left alone."
else
    (load_settings_for_a_start 2>> "$LOG_DIR/sse.log" &&
        exec nohup "$REPO/venv/bin/sovereign-sse" >> "$LOG_DIR/sse.log" 2>&1 < /dev/null) &
    STACK_PID=$!
    record_pid stack "$STACK_PID"
    echo "The Stack: started. Log: $LOG_DIR/sse.log"
fi
if ! wait_for http://127.0.0.1:3434/health "$STACK_ANSWER"; then
    echo "The Stack did not answer on port 3434."
    [ -z "$STACK_PID" ] || echo "Look at the end of $LOG_DIR/sse.log for the reason."
    stop_and_exit "it did not answer in $START_WAIT_SECONDS tries"
fi
# Asked before the bridge starts, because the bridge sends the key to this port.
confirm_port 3434 "$STACK_PID" "Stack" "$STACK_PROGRAM"

if listening 8100; then
    # Asked again, not taken from the check above: the Stack may have been slow.
    confirm_port 8100 "" "bridge" "$BRIDGE_PROGRAM"
    echo "Port 8100: your bridge is already running. Left alone."
else
    (load_settings_for_a_start 2>> "$LOG_DIR/bridge.log" && cd bridge &&
        exec nohup "$REPO/venv/bin/python" "$REPO/bridge/bridge.py" >> "$LOG_DIR/bridge.log" 2>&1 < /dev/null) &
    BRIDGE_PID=$!
    echo "The bridge: started. Log: $LOG_DIR/bridge.log"
fi
if ! wait_for http://127.0.0.1:8100/api/heartbeat "$BRIDGE_ANSWER"; then
    echo "The bridge did not answer on port 8100."
    [ -z "$BRIDGE_PID" ] || echo "Look at the end of $LOG_DIR/bridge.log for the reason."
    stop_and_exit "the bridge did not answer in $START_WAIT_SECONDS tries"
fi
confirm_port 8100 "$BRIDGE_PID" "bridge" "$BRIDGE_PROGRAM"

if [ -z "$STACK_PID" ] || [ -z "$BRIDGE_PID" ]; then
    echo "What was already running keeps the settings it was started with. If you have"
    echo "changed the settings file since, stop that service yourself and run this again."
fi

# ── The tunnel ──────────────────────────────────────────────────────────────

CONFIG="$TUNNEL_CONFIG"
TUNNEL_LINE="not running, or not started by this script"

print_config() {
    cat << 'CONFIG_END'
    tunnel: <TUNNEL-ID>
    credentials-file: <YOUR-HOME-FOLDER>/.cloudflared/<TUNNEL-ID>.json

    ingress:
      - hostname: <stack.your-domain>
        path: ^/api/
        service: http://127.0.0.1:8100
      - hostname: <stack.your-domain>
        service: http://127.0.0.1:3434
      - service: http_status:404
CONFIG_END
    echo ""
    echo "The first rule sends every path that begins /api/ to the bridge. The second"
    echo "sends everything else to the Stack. The last line is required by cloudflared"
    echo "and answers any other host name with \"not found\". These rules were written"
    echo "from reading the code. Nobody has run them end to end yet."
}

echo ""
if ! command -v cloudflared > /dev/null 2>&1; then
    echo "The tunnel: cloudflared was not found, so there is no way in from outside."
    echo "Your Stack runs on this Mac only. To change that, install cloudflared"
    echo "(brew install cloudflared) and run this script again."
elif [ ! -f "$CONFIG" ]; then
    echo "The tunnel: not set up. Your Stack runs on this Mac only."
    echo "To set up a named tunnel, do these in order. This script does none of them."
    echo ""
    echo "  1. Sign in to Cloudflare and choose your domain:"
    echo "       cloudflared tunnel login"
    echo "  2. Make the tunnel, and write down the ID it prints:"
    echo "       cloudflared tunnel create <TUNNEL-NAME>"
    echo "  3. Point a name on your domain at it:"
    echo "       cloudflared tunnel route dns <TUNNEL-NAME> <stack.your-domain>"
    echo "  4. Write this file yourself, with your own values: $CONFIG"
    echo ""
    print_config
    echo ""
    echo "  5. Check the file:   cloudflared tunnel ingress validate"
    echo "  6. Add this line to $OWNER_SETTINGS_FILE:"
    echo "       PUBLIC_BASE_URL=https://<stack.your-domain>"
    echo "     Approving a sign-in from your phone needs two more settings in that file,"
    echo "     ARRIVAL_DECIDE_SECRET and NTFY_TOPIC. Both are secrets. The guide,"
    echo "     docs/START_YOUR_OWN.md, step 9, part c, has the command that makes them."
    echo "  7. Stop the Stack and the bridge, so they start again with that setting,"
    echo "     and run this script again."
elif [ -n "$(seen tunnel)" ]; then
    echo "The tunnel: already running. Left alone."
    TUNNEL_LINE="running on this Mac"
elif [ -z "$(tunnel_name)" ]; then
    echo "The tunnel: not started. $CONFIG has no line that begins"
    echo "tunnel:  so it names no tunnel. It should look like this, with your own values:"
    echo ""
    print_config
elif ! grep -q ':8100' "$CONFIG" || ! grep -q ':3434' "$CONFIG"; then
    echo "The tunnel: not started. $CONFIG does not send"
    echo "traffic to both ports, 8100 and 3434, and the sign-in doors need both."
    echo "It should look like this, with your own values:"
    echo ""
    print_config
else
    if [ -z "$(owner_setting PUBLIC_BASE_URL)" ]; then
        echo "PUBLIC_BASE_URL is not set, so phone approvals are refused, and so is every"
        echo "sign-in door that has no address setting of its own."
    fi
    echo "A named tunnel is set up. Starting it puts your Stack on the internet, with"
    echo "your key and the sign-in doors as the only locks."
    answer=""
    read -r -p "Start the tunnel now? [y/N]: " answer || true
    echo ""
    if [ "$answer" = "y" ] || [ "$answer" = "Y" ]; then
        # It looks at both ports itself, now, after the wait for the answer.
        start_tunnel || stop_and_exit "a port could not be confirmed before the tunnel was started"
        # Three seconds: long enough for a tunnel with a bad config to have
        # stopped again. Kept from the earlier script; not measured. If it takes
        # longer to fail, the line below is wrong and the log is right.
        sleep 3
        if [ -n "$(seen tunnel)" ]; then
            echo "The tunnel: started. Log: $LOG_DIR/tunnel.log"
            TUNNEL_LINE="running on this Mac"
        else
            echo "The tunnel: it started and stopped again. Look at $LOG_DIR/tunnel.log"
            TUNNEL_LINE="stopped again just after it was started"
        fi
    else
        echo "The tunnel: not started."
    fi
fi

# ── What this can prove from here, and what it cannot ───────────────────────

HEARTBEAT="no"
if answers http://127.0.0.1:8100/api/heartbeat '"status": ?"ok"'; then HEARTBEAT="yes"; fi

# Asked again here: the question about the tunnel may have waited a long time.
confirm_port 3434 "$STACK_PID" "Stack" "$STACK_PROGRAM"
confirm_port 8100 "$BRIDGE_PID" "bridge" "$BRIDGE_PROGRAM"

# The key goes to curl on its standard input, never on its command line, where
# any program on this Mac could read it, and it is not exported.
KEY_FOR_CURL="$(owner_setting BRIDGE_TOKEN)"
KEY_FOR_CURL="${KEY_FOR_CURL//\\/\\\\}"
KEY_FOR_CURL="${KEY_FOR_CURL//\"/\\\"}"
CALLED="no"
REPLY_BODY="$(printf 'header = "Authorization: Bearer %s"\n' "$KEY_FOR_CURL" |
    local_curl -K - -X POST http://127.0.0.1:8100/api/call \
        -H 'Content-Type: application/json' \
        -d '{"tool":"heartbeat","arguments":{}}' 2> /dev/null)" || REPLY_BODY=""
if [[ "$REPLY_BODY" =~ \"ok\":\ ?true ]]; then CALLED="yes"; fi

echo ""
echo "Checked just now, from this Mac:"
if [ "$HEARTBEAT" = yes ]; then
    echo "  yes  the bridge's heartbeat says ok"
else
    echo "  NO   the bridge answers, but its heartbeat does not say ok"
fi
if [ "$CALLED" = yes ]; then
    echo "  yes  one call with your key went through the bridge to the Stack and back"
else
    echo "  NO   a call with your key did not go through. If either service was already"
    echo "       running, it may hold an older key: stop both and run this again."
fi
echo "  The tunnel: $TUNNEL_LINE."
echo ""
echo "NOT checked, because it cannot be checked from here:"
echo "  whether anything outside this Mac can reach your Stack. To find out, turn off"
echo "  wifi on your phone and open  https://<stack.your-domain>/health  and"
echo "  https://<stack.your-domain>/api/heartbeat  in its browser."
echo ""
echo "What this script started stops when this Mac restarts or you log out."
echo "To have it come back when you log in: scripts/README.md, \"Startup files\"."

if [ "$HEARTBEAT" != yes ] || [ "$CALLED" != yes ]; then
    exit 1
fi
