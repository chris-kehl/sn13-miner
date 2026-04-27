#!/bin/bash
export PYTHONPATH=/Users/chriskehl/data-universe
cd /Users/chriskehl/data-universe
set -a && source .env && set +a
exec python3 scripts/monitor_and_improve.py >> /Volumes/myDrive/AI/sn13-miner/monitor.log 2>&1
