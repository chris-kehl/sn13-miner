#!/bin/bash
# data_clawd - SN13 Bittensor miner startup script
export PYTHONPATH=/Users/chriskehl/data-universe
cd /Users/chriskehl/data-universe
set -a && source .env && set +a
exec python3 neurons/miner_delisting_safe.py \
  --wallet.name validator \
  --wallet.hotkey default \
  --netuid 13 \
  --logging.info \
  --neuron.database_name /Volumes/myDrive/AI/sn13-miner/SqliteMinerStorage.sqlite \
  --miner_upload_state_file /Volumes/myDrive/AI/sn13-miner/state_file.json
