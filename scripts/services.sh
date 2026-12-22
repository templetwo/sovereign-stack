# shellcheck shell=bash
#
# What start_always_on.sh, scripts/manage, scripts/monitor and the start_*.sh
# wrappers need to know about the services on this Mac, in one place so they
# cannot drift apart: the logs, who holds a port, how the tunnel is started, and
# which process may be signalled. To be sourced, not run. Works in the bash 3.2 that macOS ships.
#
# The two functions that let the key or the tunnel loose, load_settings_for_a_start
# and start_tunnel, look at the ports themselves. A caller cannot forget to.

# shellcheck source=scripts/owner_settings.sh
. "$(dirname "${BASH_SOURCE[0]}")/owner_settings.sh"

LOG_DIR="$HOME/.sovereign"
TUNNEL_CONFIG="$HOME/.cloudflared/config.yml"

# TUNNEL_METRICS. Not a limit: the address where src/sovereign_stack/
# connectivity.py asks the tunnel how many connections it has. It must match.
TUNNEL_METRICS="127.0.0.1:20241"

# LOCAL_CALL_SECONDS. The longest one call to this Mac may take.
#   Set by the builder of 2026-12-22. Why: a hung service must not hang a
#   script. Measured from: not measured. When reached: that call counts as not
#   answered or, where the question is whether a port is taken, as taken.
LOCAL_CALL_SECONDS=10

# ── Logs ────────────────────────────────────────────────────────────────────

# The logs can hold addresses that work as keys (an approval link carries its own
# signature), so the folder and the logs are closed to other users, ones that
# already existed included. Call this before anything writes to a log.
prepare_logs() {
    umask 077
    mkdir -p "$LOG_DIR"
    chmod 700 "$LOG_DIR"
    local log
    for log in sse bridge tunnel; do
        : >> "$LOG_DIR/$log.log"
        chmod 600 "$LOG_DIR/$log.log"
    done
}

# ── Who holds a port ────────────────────────────────────────────────────────

# -q first: ignore ~/.curlrc. --noproxy '*': a proxy setting must never carry a
# call to this Mac somewhere else.
local_curl() { curl -q --noproxy '*' -s -m "$LOCAL_CALL_SECONDS" "$@"; }

listeners() { lsof -tiTCP:"$1" -sTCP:LISTEN 2> /dev/null || true; }
listening() { [ -n "$(listeners "$1")" ]; }

STACK_PROGRAM='sovereign-sse'
BRIDGE_PROGRAM='bridge\.py'

# expected_listener <port> <pid just started, or empty> <program>
#
# True only when every process listening on the port is known to be the right
# one. For a service just started, that is the very process that was started. For
# one that was already running, it is a process of this user whose command is the
# expected program. Anything else, "cannot tell" included, is false.
expected_listener() {
    local port="$1" started="$2" program="$3" pids pid uid
    pids="$(listeners "$port")"
    [ -n "$pids" ] || return 1
    for pid in $pids; do
        if [ -n "$started" ]; then
            [ "$pid" = "$started" ] || return 1
            continue
        fi
        uid="$(ps -ww -o uid= -p "$pid" 2> /dev/null | tr -d '[:space:]')" || return 1
        [ "$uid" = "$(id -u)" ] || return 1
        [[ "$(ps -ww -o command= -p "$pid" 2> /dev/null)" =~ (^|[[:space:]/])$program([[:space:]]|$) ]] || return 1
    done
}

# Does anything at all answer on the port? lsof does not show this user another
# user's listener, so a plain connection is tried as well, with nothing secret in
# it. curl's exit code 7 is "could not connect"; every other result means
# something is there.
something_answers() {
    local code=0
    local_curl -o /dev/null "http://127.0.0.1:$1/" > /dev/null 2>&1 || code=$?
    [ "$code" -ne 7 ]
}

# port_is_safe <port> <name> <program>: free, or held by the expected program of
# this user. If not, says why.
port_is_safe() {
    if listening "$1"; then
        expected_listener "$1" "" "$3" && return 0
        echo "Port $1 is held by something that cannot be confirmed to be your $2."
    elif something_answers "$1"; then
        # A service of ours may have come up between the two questions.
        expected_listener "$1" "" "$3" && return 0
        echo "Something answers on port $1, but this user cannot see what it is. It may"
        echo "belong to another user of this Mac, so it cannot be taken for your $2."
    else
        return 0
    fi
    echo "See what holds the port:  sudo lsof -nP -iTCP:$1 -sTCP:LISTEN"
    return 1
}

# Both ports, before anything starts: the Stack sends the key to the bridge's
# port, and the bridge sends it to the Stack's, so neither may start beside a
# port that is in doubt.
both_ports_are_safe() {
    local unsafe=0
    port_is_safe 3434 "Stack" "$STACK_PROGRAM" || unsafe=1
    port_is_safe 8100 "bridge" "$BRIDGE_PROGRAM" || unsafe=1
    return "$unsafe"
}

# load_settings_for_a_start: the owner's settings, for starting the Stack or the
# bridge. The ports are looked at first and the settings loaded second. Returns 1,
# with the reason on standard error and nothing loaded, if a port is in doubt or
# the settings cannot be used. Call it in the subshell that then becomes the
# service.
load_settings_for_a_start() {
    both_ports_are_safe >&2 || return 1
    load_owner_settings
}

# ── The tunnel ──────────────────────────────────────────────────────────────

# The tunnel named in the owner's own cloudflared config, or nothing.
tunnel_name() {
    [ -f "$TUNNEL_CONFIG" ] || return 0
    sed -n "s/^tunnel:[[:space:]]*//p" "$TUNNEL_CONFIG" | head -n 1 |
        sed "s/[[:space:]]*#.*//; s/[[:space:]]*$//; s/[\"']//g"
}

# Runs the owner's named tunnel in the background and leaves its pid in
# STARTED_TUNNEL_PID. Call prepare_logs first.
#
# start_tunnel in-foreground: the calling script itself becomes the tunnel, and
# what it says goes where that script's output goes. For scripts/start_tunnel.sh,
# because launchd takes a job that puts its work in the background for one that
# has ended. The checks and the environment are the same.
#
# Both ports are looked at immediately before the launch, because the tunnel puts
# whatever holds them on the internet. Each must be held by the expected program of
# this user; a free port will not do either. If not, this says why on standard
# error, launches nothing and returns 1.
#
# cloudflared needs none of the owner's settings, so it is given exactly two
# names, HOME (where its config is) and PATH. This is a list of what it may have,
# not of what is taken away: a setting added later cannot reach it.
start_tunnel() {
    if ! expected_listener 3434 "" "$STACK_PROGRAM"; then
        echo "The tunnel was not started: port 3434 is not held by your own Stack." >&2
        return 1
    fi
    if ! expected_listener 8100 "" "$BRIDGE_PROGRAM"; then
        echo "The tunnel was not started: port 8100 is not held by your own bridge." >&2
        # Not said to a startup file: its owner uses that way and not the script.
        [ "${1:-}" = in-foreground ] || echo "(./start_always_on.sh starts both.)" >&2
        return 1
    fi
    local tunnel=(cloudflared tunnel --metrics "$TUNNEL_METRICS" run "$(tunnel_name)")
    if [ "${1:-}" = in-foreground ]; then
        exec env -i HOME="$HOME" PATH="$PATH" "${tunnel[@]}"
    fi
    env -i HOME="$HOME" PATH="$PATH" nohup "${tunnel[@]}" \
        >> "$LOG_DIR/tunnel.log" 2>&1 < /dev/null &
    STARTED_TUNNEL_PID=$!
    record_pid tunnel "$STARTED_TUNNEL_PID"
}

# ── Which process is which ──────────────────────────────────────────────────

# looks_like <stack|tunnel> <command>: loose, for REPORTING only. Never by itself
# a reason to signal a process.
looks_like() {
    case "$1" in
        stack) [[ "$2" =~ (^|[[:space:]/])sovereign-sse$ ]] ;;
        tunnel) [[ "$2" =~ ^([^[:space:]]*/)?cloudflared[[:space:]](.*[[:space:]])?tunnel[[:space:]](.*[[:space:]])?run([[:space:]]|$) ]] ;;
    esac
}

# is_exactly <stack|tunnel> <command> <clone folder>: strict, for signals. The
# Stack is this clone's own program, alone or under python. The tunnel is a
# cloudflared run whose last word is the tunnel in the owner's config.
is_exactly() {
    local command="$2" program="$3/venv/bin/sovereign-sse" before name
    case "$1" in
        stack)
            [ "$command" = "$program" ] && return 0
            before="${command%" $program"}"
            [ "$before" != "$command" ] && [[ "$before" =~ ^(/.*/)?[Pp]ython[0-9.]*$ ]]
            ;;
        tunnel)
            name="$(tunnel_name)"
            [ -n "$name" ] || return 1
            before="${command%" run $name"}"
            [ "$before" != "$command" ] &&
                [[ "$before" =~ ^(/.*/)?cloudflared[[:space:]]tunnel([[:space:]]--[a-z-]+[[:space:]][^[:space:]]+)*$ ]]
            ;;
    esac
}

# Every process as "pid uid command".
all_processes() { ps -axww -o pid=,uid=,command= 2> /dev/null || true; }

# seen <stack|tunnel>: the pids of anything that looks like it, of any user, on
# one line. Nothing found is an empty answer, not an error.
seen() {
    local pid uid command found=""
    while read -r pid uid command; do
        if looks_like "$1" "$command"; then found="$found $pid"; fi
    done <<< "$(all_processes)"
    echo "${found# }"
}

record_pid() { echo "$2" > "$LOG_DIR/$1.pid"; } # record_pid <stack|tunnel> <pid>

# ours_to_signal <stack|tunnel> <clone folder>: the pids a stop may signal, on
# one line. Only this user's processes, and of those only an exact match, or the
# process recorded when one of these scripts started it, if it still looks right.
ours_to_signal() {
    local pid uid command me recorded="" found=""
    me="$(id -u)"
    if [ -f "$LOG_DIR/$1.pid" ]; then read -r recorded < "$LOG_DIR/$1.pid" || true; fi
    while read -r pid uid command; do
        [ "$uid" = "$me" ] || continue
        if is_exactly "$1" "$command" "$2"; then
            found="$found $pid"
        elif [ "$pid" = "$recorded" ] && looks_like "$1" "$command"; then
            found="$found $pid"
        fi
    done <<< "$(all_processes)"
    echo "${found# }"
}

# stop_service <stack|tunnel> <name> <clone folder>
#
# Signals one process at most. Returns 0 when it was signalled or there was
# nothing to stop, and 1 when something is running that was not signalled. A
# failed signal is reported and does not end the calling script.
stop_service() {
    local pids others
    pids="$(ours_to_signal "$1" "$3")"
    others="$(seen "$1")"
    if [ -z "$pids" ] && [ -z "$others" ]; then
        echo "$2 not running"
        return 0
    fi
    if [ -z "$pids" ]; then
        echo "$2: something like it is running, but it is not confirmed to be yours, so"
        echo "nothing was stopped. Process: $others"
        return 1
    fi
    case "$pids" in
        *' '*)
            echo "$2: more than one process matches, so nothing was stopped. Processes: $pids"
            echo "Look at each with  ps -p <PID>  and stop the right one yourself."
            return 1
            ;;
    esac
    if ! kill "$pids" 2> /dev/null; then
        echo "$2: process $pids could not be stopped"
        return 1
    fi
    rm -f "$LOG_DIR/$1.pid"
    echo "$2 stopped (PID: $pids)"
}
