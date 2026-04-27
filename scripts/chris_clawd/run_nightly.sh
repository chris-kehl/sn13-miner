#!/bin/bash
# chris_clawd — nightly report 10:00 PM
export PYTHONPATH=/Users/chriskehl/data-universe
cd /Users/chriskehl/data-universe
set -a && source .env && set +a
python3 scripts/chris_clawd/send_report.py nightly >> /Volumes/myDrive/AI/sn13-miner/chris_clawd.log 2>&1
