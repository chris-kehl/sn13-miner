#!/bin/bash
# Wrapper: loads Bittensor wallet config + password + Telegram credentials
# from /root/data-universe/.env, then runs the auto-reregister watchdog.
#
# Deploy:
#   sudo cp scripts/run_auto_reregister.sh /root/run_auto_reregister.sh
#   sudo chmod +x /root/run_auto_reregister.sh
#
# Add to crontab (root):
#   */5 * * * * /root/run_auto_reregister.sh >> /var/log/auto_reregister.log 2>&1
set -a
[ -f /root/data-universe/.env ] && . /root/data-universe/.env
set +a
exec /root/data-universe/venv/bin/python3 /root/data-universe/scripts/auto_reregister.py "$@"
