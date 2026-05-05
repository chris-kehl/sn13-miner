#!/bin/bash
# SN13 miner wrapper.
#
# Reads operator-specific values from .env (MINER_WALLET_NAME,
# MINER_HOTKEY_NAME, MINER_AXON_EXTERNAL_IP, optional MINER_DB,
# MINER_STATE_FILE, NETUID, USE_TOR_PROXY).
#
# Behaviour:
#   * Starts miner.py and watches the PID. Restarts only if it exits.
#   * Periodically attempts to refresh dynamic-desirability config via
#     scripts/update_scraping_config.py BUT NEVER kills the miner based
#     on its result. DD updates are picked up on the next manual
#     `pm2 restart`. This avoids a class of crash-loops where DD-script
#     errors (missing file, import crash, transient 401) get
#     misinterpreted as "config changed".
#   * Tolerates a missing update_scraping_config.py.

# Note: we deliberately do NOT use `set -u`/`set -e`. .env files may contain
# password literals with `$` characters (e.g. NET011$net$), and `set -u` would
# trigger unbound-variable errors when bash expands those during `source`.
# Required variables are still guarded explicitly via `: "${VAR:?...}"` below.

REPO=${REPO:-$HOME/data-universe}
PYTHON=${PYTHON:-$REPO/venv/bin/python3}
LOG_DIR=${LOG_DIR:-$REPO/logs}
MINER_DB_DEFAULT=${MINER_DB:-$REPO/SqliteMinerStorage.sqlite}
MINER_STATE_FILE_DEFAULT=${MINER_STATE_FILE:-$REPO/state_file.json}
DD_CHECK_SECS=${DD_CHECK_SECS:-1800}
POLL_SECS=${POLL_SECS:-30}
LOG_KEEP=${LOG_KEEP:-10}
DD_SCRIPT="$REPO/scripts/update_scraping_config.py"

MINER_PID=""

export PYTHONPATH="$REPO"
cd "$REPO"
[[ -f "$REPO/venv/bin/activate" ]] && source "$REPO/venv/bin/activate"
set -a; source "$REPO/.env"; set +a

: "${MINER_WALLET_NAME:?MINER_WALLET_NAME must be set in .env}"
: "${MINER_HOTKEY_NAME:?MINER_HOTKEY_NAME must be set in .env}"
: "${MINER_AXON_EXTERNAL_IP:?MINER_AXON_EXTERNAL_IP must be set in .env}"
export MINER_WALLET_NAME MINER_HOTKEY_NAME

# Resolve effective DB / state path AFTER sourcing .env so operator overrides win.
EFF_MINER_DB="${MINER_DB:-$MINER_DB_DEFAULT}"
EFF_MINER_STATE_FILE="${MINER_STATE_FILE:-$MINER_STATE_FILE_DEFAULT}"

if [ "${USE_TOR_PROXY:-}" = "true" ]; then
    export ALL_PROXY="socks5://127.0.0.1:9050"
    export HTTPS_PROXY="socks5://127.0.0.1:9050"
fi

mkdir -p "$LOG_DIR"

_log() { echo "[$(date '+%Y-%m-%d %H:%M:%S')] $*"; }

# Best-effort DD refresh. Always returns 0 so callers don't trigger restarts.
_update_config_safe() {
    if [[ ! -f "$DD_SCRIPT" ]]; then
        _log "DD script missing: $DD_SCRIPT - skipping DD update"
        return 0
    fi
    if "$PYTHON" "$DD_SCRIPT"; then
        _log "DD update completed"
    else
        _log "DD update failed (continuing without restart)"
    fi
    return 0
}

_start_miner() {
    local logfile="$LOG_DIR/miner_$(date '+%Y%m%d_%H%M%S').log"
    ln -sf "$logfile" "$LOG_DIR/miner_latest.log"
    ls -t "$LOG_DIR"/miner_2*.log 2>/dev/null | tail -n +$(( LOG_KEEP + 1 )) | xargs rm -f 2>/dev/null

    _log "Starting miner -> $logfile"

    local args=(
        --wallet.name "$MINER_WALLET_NAME"
        --wallet.hotkey "$MINER_HOTKEY_NAME"
        --netuid "${NETUID:-13}"
        --axon.external_ip "$MINER_AXON_EXTERNAL_IP"
        --logging.info
    )
    if [[ "$EFF_MINER_DB" != "$REPO/SqliteMinerStorage.sqlite" ]]; then
        args+=( --neuron.database_name "$EFF_MINER_DB" )
    fi
    if [[ "$EFF_MINER_STATE_FILE" != "$REPO/state_file.json" ]]; then
        args+=( --miner_upload_state_file "$EFF_MINER_STATE_FILE" )
    fi

    "$PYTHON" "$REPO/neurons/miner.py" "${args[@]}" >> "$logfile" 2>&1 &
    MINER_PID=$!
    _log "Miner PID: $MINER_PID"
}

# Forward SIGTERM/SIGINT to the running miner.py so pm2 restarts/stops don't
# leave an orphaned child Python process behind.
_shutdown() {
    if [[ -n "$MINER_PID" ]] && kill -0 "$MINER_PID" 2>/dev/null; then
        _log "Received signal — forwarding to miner PID $MINER_PID"
        kill -TERM "$MINER_PID" 2>/dev/null
        wait "$MINER_PID" 2>/dev/null
    fi
    exit 0
}
trap _shutdown SIGTERM SIGINT

_log "=== SN13 miner startup ==="
_log "Fetching live desirability list..."
_update_config_safe

LAST_DD_CHECK=$(date +%s)

while true; do
    _start_miner

    RESTART_REASON=""

    while true; do
        sleep "$POLL_SECS"

        if ! kill -0 "$MINER_PID" 2>/dev/null; then
            RESTART_REASON="miner exited unexpectedly"
            break
        fi

        NOW=$(date +%s)
        if (( NOW - LAST_DD_CHECK >= DD_CHECK_SECS )); then
            _log "Refreshing DD config in background..."
            _update_config_safe
            LAST_DD_CHECK=$(date +%s)
        fi
    done

    _log "Restarting miner. Reason: ${RESTART_REASON:-unknown}"
    [[ "$RESTART_REASON" == "miner exited unexpectedly" ]] && sleep 10
done
