# shellcheck shell=bash
#
# Reads the owner's settings file into the environment. To be sourced, not run:
#
#   . scripts/owner_settings.sh
#   (load_owner_settings && exec <the program that needs the settings>)
#   address="$(owner_setting PUBLIC_BASE_URL)"
#
# Load in a subshell, as above, so that only the program that needs the settings
# is given them, and not every small tool the calling script runs afterwards.
#
# WHY THIS EXISTS. The Stack process (sovereign-sse) takes its settings from its
# environment and from nowhere else. The owner writes them in one file,
# ~/.config/sovereign-bridge.env. So whatever starts the Stack must read that
# file first: the start script, the launchd wrapper and scripts/manage all use
# this one function.
#
# HOW IT READS. One NAME=value per line, the way bridge/bridge.py reads the same
# file: the value is trimmed, and quotes around it are dropped. The file is READ,
# never run as a script, so a stray command in it does nothing. Blank lines and
# lines beginning with # are skipped. The file's value replaces one already in
# the environment, because the file is the one place an owner writes them.
#
# WHAT IT PRINTS. Never a value and never the text of a line. A line it cannot
# use is named by its number only.
#
# Works in the bash 3.2 that macOS ships.

OWNER_SETTINGS_FILE="$HOME/.config/sovereign-bridge.env"

load_owner_settings() {
    local file="$OWNER_SETTINGS_FILE"
    local others line name value number=0

    if [ ! -f "$file" ]; then
        echo "The settings file is missing: $file" >&2
        echo "It holds the key to your Stack. docs/START_YOUR_OWN.md, step 4, makes it." >&2
        return 1
    fi

    # Characters 5 to 10 of the mode are what the group and everyone else may
    # do. (ls, not stat: stat takes different options on macOS and Linux.)
    others="$(ls -lLd "$file" | cut -c5-10)"
    if [ "$others" != "------" ]; then
        echo "The settings file can be read or changed by other users of this Mac: $file" >&2
        echo "It holds the key to your Stack. Close it with:  chmod 600 \"$file\"" >&2
        return 1
    fi
    if [ ! -r "$file" ]; then
        echo "The settings file cannot be read by this user: $file" >&2
        return 1
    fi

    # Only the file may supply the key: one left over in the shell would start
    # the Stack with a key the bridge does not have.
    unset BRIDGE_TOKEN

    while IFS= read -r line || [ -n "$line" ]; do
        number=$((number + 1))
        line="${line%$'\r'}"
        case "$line" in
            '' | '#'*) continue ;;
        esac
        if ! [[ "$line" =~ ^[A-Za-z_][A-Za-z0-9_]*= ]]; then
            if [[ "$line" =~ [^[:space:]] ]]; then
                echo "Settings file: line $number is not NAME=value, so it was skipped." >&2
            fi
            continue
        fi
        name="${line%%=*}"
        value="${line#*=}"
        value="${value#"${value%%[![:space:]]*}"}"
        value="${value%"${value##*[![:space:]]}"}"
        while [ "${value#\"}" != "$value" ]; do value="${value#\"}"; done
        while [ "${value%\"}" != "$value" ]; do value="${value%\"}"; done
        while [ "${value#\'}" != "$value" ]; do value="${value#\'}"; done
        while [ "${value%\'}" != "$value" ]; do value="${value%\'}"; done
        if ! export "$name=$value" 2>/dev/null; then
            echo "Settings file: line $number names something that cannot be set, so it was skipped." >&2
        fi
    done < "$file"

    if [ -z "${BRIDGE_TOKEN:-}" ]; then
        echo "The settings file has no BRIDGE_TOKEN, so the Stack would refuse everyone: $file" >&2
        echo "docs/START_YOUR_OWN.md, step 4, shows how to make one." >&2
        return 1
    fi
    return 0
}

# owner_setting <NAME>: one setting's value on standard output, or nothing. The
# caller's own environment is left as it was.
owner_setting() {
    (
        unset "$1"
        load_owner_settings > /dev/null 2>&1 || true
        printf '%s' "${!1:-}"
    )
}
