#!/bin/bash
# SN13 miner wrapper (alternate layout: state files under $HOME/sn13-miner)
# with live desirability auto-update.
#
# All operator-specific values (wallet name, hotkey, axon IP, paths) are
# sourced from .env so this script can live in version control without leaking
# any deployment-specific information. See .env.example for the full list.

REPO=${REPO:-$HOME/data-universe}
PYTHON=${PYTHON:-$REPO/venv/bin/python3}
LOG_DIR=${LOG_DIR:-$HOME/sn13-miner/logs}
MINER_DB=${MINER_DB:-$HOME/sn13-miner/SqliteMinerStorage.sqlite}
MINER_STATE_FILE=${MINER_STATE_FILE:-$HOME/sn13-miner/state_file.json}
DD_CHECK_SECS=${DD_CHECK_SECS:-1800}
POLL_SECS=${POLL_SECS:-30}
LOG_KEEP=${LOG_KEEP:-10}

MINER_PID=""

export PYTHONPATH="$REPO"
cd "$REPO"
source "$REPO/venv/bin/activate"
set -a; source "$REPO/.env"; set +a

# Required after sourcing .env. The DD API signs with this hotkey; the running
# miner registers as this hotkey. Both must point at a hotkey registered on
# netuid 13.
: "${MINER_WALLET_NAME:?MINER_WALLET_NAME must be set in .env}"
: "${MINER_HOTKEY_NAME:?MINER_HOTKEY_NAME must be set in .env}"
: "${MINER_AXON_EXTERNAL_IP:?MINER_AXON_EXTERNAL_IP must be set in .env}"
export MINER_WALLET_NAME MINER_HOTKEY_NAME

# Route all httpx + aiohttp + curl traffic through Tor on datacenter IP
# (avoids Macrocosmos API 404 / Reddit 403 from Hetzner ASN).
if [ "${USE_TOR_PROXY:-}" = "true" ]; then
    export ALL_PROXY="socks5://127.0.0.1:9050"
    export HTTPS_PROXY="socks5://127.0.0.1:9050"
fi

mkdir -p "$LOG_DIR"

_log() { echo "[$(date '+%Y-%m-%d %H:%M:%S')] $*"; }

_update_config() {
    "$PYTHON" "$REPO/scripts/update_scraping_config.py"
}

_start_miner() {
    local logfile="$LOG_DIR/miner_$(date '+%Y%m%d_%H%M%S').log"
    ln -sf "$logfile" "$LOG_DIR/miner_latest.log"
    ls -t "$LOG_DIR"/miner_2*.log 2>/dev/null | tail -n +$(( LOG_KEEP + 1 )) | xargs rm -f 2>/dev/null

    _log "Starting miner -> $logfile"

    "$PYTHON" "$REPO/neurons/miner.py" \
        --wallet.name "$MINER_WALLET_NAME" \
        --wallet.hotkey "$MINER_HOTKEY_NAME" \
        --netuid "${NETUID:-13}" \
        --axon.external_ip "$MINER_AXON_EXTERNAL_IP" \
        --logging.info \
        --neuron.database_name "$MINER_DB" \
        --miner_upload_state_file "$MINER_STATE_FILE" \
        >> "$logfile" 2>&1 &

    MINER_PID=$!
    _log "Miner PID: $MINER_PID"
}

_log "=== SN13 miner startup ==="
_log "Fetching live desirability list..."
_update_config || true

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
            _log "Checking desirability list for updates..."
            if ! _update_config; then
                RESTART_REASON="desirability list updated"
                _log "Config changed - stopping miner PID $MINER_PID"
                kill "$MINER_PID" 2>/dev/null
                wait "$MINER_PID" 2>/dev/null
                break
            else
                _log "Desirability list unchanged"
            fi
            LAST_DD_CHECK=$(date +%s)
        fi
    done

    _log "Restarting miner. Reason: ${RESTART_REASON:-unknown}"
    [[ "$RESTART_REASON" == "miner exited unexpectedly" ]] && sleep 10
done
