#!/bin/bash
# data_clawd - SN13 Bittensor miner startup script (Hetzner VPS)
export PYTHONPATH=$HOME/data-universe
cd $HOME/data-universe
source $HOME/data-universe/venv/bin/activate
set -a && source .env && set +a
exec python3 neurons/miner_delisting_safe.py \
  --wallet.name validator \
  --wallet.hotkey default \
  --netuid 13 \
  --logging.info \
  --neuron.database_name $HOME/sn13-miner/SqliteMinerStorage.sqlite \
  --miner_upload_state_file $HOME/sn13-miner/state_file.json
