#!/bin/bash
# chris_clawd — morning report 4:30 AM
export PYTHONPATH=/Users/chriskehl/data-universe
cd /Users/chriskehl/data-universe
set -a && source .env && set +a
python3 scripts/chris_clawd/send_report.py morning >> /Volumes/myDrive/AI/sn13-miner/chris_clawd.log 2>&1
