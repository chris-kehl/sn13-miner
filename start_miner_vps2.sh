#!/bin/bash
# data_clawd — SN13 miner (VPS2) with live desirability auto-update
# Polls the DD API every 30 min; restarts miner + rotates log if config changes.

REPO=$HOME/data-universe
PYTHON=$REPO/venv/bin/python3
LOG_DIR=$HOME/sn13-miner/logs
DD_CHECK_SECS=1800
POLL_SECS=30
LOG_KEEP=10

MINER_PID=""

export PYTHONPATH="$REPO"
cd "$REPO"
source "$REPO/venv/bin/activate"
set -a; source "$REPO/.env"; set +a

# Identifies which wallet/hotkey update_scraping_config.py should sign DD API
# requests with. Must match the --wallet.name / --wallet.hotkey passed to the
# miner below so the API trusts the call.
export MINER_WALLET_NAME="validator"
export MINER_HOTKEY_NAME="sn13_vps2"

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
        --wallet.name validator \
        --wallet.hotkey sn13_vps2 \
        --netuid 13 \
        --axon.external_ip 178.105.60.37 \
        --logging.info \
        --neuron.database_name $HOME/sn13-miner/SqliteMinerStorage.sqlite \
        --miner_upload_state_file $HOME/sn13-miner/state_file.json \
        >> "$logfile" 2>&1 &

    MINER_PID=$!
    _log "Miner PID: $MINER_PID"
}

_log "=== data_clawd VPS2 miner startup ==="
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
