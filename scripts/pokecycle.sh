#!/usr/bin/env bash
# pokecycle.sh - Shell fallback frame cycler for PokeBar
# Author: Aditya Malkar (https://github.com/adimalkar)
# License: MIT

SOURCE_PATH="${BASH_SOURCE[0]}"
SCRIPT_DIR="$(cd "$(dirname "$SOURCE_PATH")" && pwd)"
BIN="$SCRIPT_DIR/pokecycle"

# Use compiled C binary if present (and not a symlink/hardlink to this script)
if [ -x "$BIN" ] && [ ! "$BIN" -ef "$SOURCE_PATH" ]; then
    exec "$BIN"
fi

strip_trailing_slashes() {
    local p="$1"
    while [ "${#p}" -gt 1 ] && [ "${p%/}" != "$p" ]; do
        p="${p%/}"
    done
    printf '%s' "$p"
}

read_nonneg_int() {
    local file="$1"
    local raw=""
    local ws=$' \t'
    local LC_ALL=C
    [ -r "$file" ] || return 1
    IFS= read -r raw < "$file" || true
    # Mirror pokecycle.c: allow only ASCII spaces/tabs and at most one trailing CR
    raw="${raw#"${raw%%[!$ws]*}"}"
    raw="${raw%$'\r'}"
    raw="${raw%"${raw##*[!$ws]}"}"
    [[ "$raw" =~ ^[0-9]+$ ]] || return 1

    # Strip leading zeros to avoid octal parsing and overflow before bounds check
    raw="${raw#"${raw%%[!0]*}"}"
    [ -z "$raw" ] && raw="0"
    if [ "${#raw}" -gt 10 ] || [ "$((10#$raw))" -gt 2147483647 ]; then
        return 1
    fi
    printf '%s' "$((10#$raw))"
}

HOME_DIR="${HOME:-/tmp}"
if [ -n "${POKEBAR_CURRENT_DIR:-}" ]; then
    CURRENT_DIR="$(strip_trailing_slashes "$POKEBAR_CURRENT_DIR")"
elif [ -n "${POKEBAR_DIR:-}" ]; then
    PB_DIR="$(strip_trailing_slashes "$POKEBAR_DIR")"
    if [ "$PB_DIR" = "/" ]; then
        CURRENT_DIR="/current"
    else
        CURRENT_DIR="${PB_DIR}/current"
    fi
else
    HOME_CLEAN="$(strip_trailing_slashes "$HOME_DIR")"
    if [ "$HOME_CLEAN" = "/" ]; then
        CURRENT_DIR="/.config/pokebar/current"
    else
        CURRENT_DIR="${HOME_CLEAN}/.config/pokebar/current"
    fi
fi

DIR_PREFIX="$CURRENT_DIR"
[ "$DIR_PREFIX" = "/" ] && DIR_PREFIX=""

TOTAL=0
if meta_val="$(read_nonneg_int "${DIR_PREFIX}/meta.txt")" && [ "$meta_val" -gt 0 ]; then
    TOTAL="$meta_val"
else
    counted=0
    while [ "$counted" -lt 4096 ]; do
        [ -e "${DIR_PREFIX}/frame_${counted}.png" ] || break
        counted=$((counted + 1))
    done
    if [ "$counted" -gt 0 ]; then
        TOTAL="$counted"
    else
        TOTAL=4
    fi
fi

IS_CUSTOM_STATE=0
if [ -n "${POKEBAR_STATE_FILE:-}" ]; then
    STATE_FILE="$POKEBAR_STATE_FILE"
    IS_CUSTOM_STATE=1
elif [ -d "/dev/shm" ] && [ -w "/dev/shm" ] && [ -x "/dev/shm" ]; then
    STATE_FILE="/dev/shm/pokebar_idx"
else
    STATE_FILE="/tmp/pokebar_idx"
fi

step_state_file() {
    local state_file="$1"
    local total="$2"
    local val=0
    local next=0

    if command -v flock >/dev/null 2>&1; then
        # Open for append without truncating so flock serializes readers/writers
        { exec 9>>"$state_file"; } 2>/dev/null || return 1
        if ! flock -x 9 2>/dev/null; then
            exec 9>&-
            return 1
        fi
        if val="$(read_nonneg_int "$state_file")"; then
            IDX="$val"
        else
            IDX=0
        fi
        IDX=$((IDX % total))
        next=$(((IDX + 1) % total))
        if ! printf '%s\n' "$next" > "$state_file" 2>/dev/null; then
            exec 9>&-
            return 1
        fi
        exec 9>&-
        return 0
    fi

    if [ -e "$state_file" ] && [ ! -w "$state_file" ]; then
        return 1
    fi
    if val="$(read_nonneg_int "$state_file")"; then
        IDX="$val"
    else
        IDX=0
    fi
    IDX=$((IDX % total))
    next=$(((IDX + 1) % total))
    printf '%s\n' "$next" > "$state_file" 2>/dev/null || return 1
    return 0
}

IDX=0
if ! step_state_file "$STATE_FILE" "$TOTAL"; then
    IDX=0
    if [ "$IS_CUSTOM_STATE" -eq 0 ] && [ "$STATE_FILE" != "/tmp/pokebar_idx" ]; then
        STATE_FILE="/tmp/pokebar_idx"
        if ! step_state_file "$STATE_FILE" "$TOTAL"; then
            IDX=0
        fi
    fi
fi

printf '%s/frame_%s.png\n' "$DIR_PREFIX" "$IDX"
