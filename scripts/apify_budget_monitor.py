#!/usr/bin/env python3
"""Periodic Apify-budget alerter (Layer 2 of the budget watchdog).

Designed to run from cron every 30 minutes. Compares current Apify monthly
usage against percentage thresholds (50% / 80% / 95%) and sends a Telegram
alert when a NEW threshold is crossed within the current monthly cycle.

A small JSON state file (default /var/log/apify_budget_state.json) tracks
which thresholds have already been alerted on, so the operator gets at most
one ping per threshold per monthly cycle.

Telegram credentials are read from .env (TELEGRAM_BOT_TOKEN +
TELEGRAM_OWNER_ID) using the same pattern as scripts/sn13_daily_report.py.

Cron example (every 30 min):
    */30 * * * * /root/data-universe/venv/bin/python \\
        /root/data-universe/scripts/apify_budget_monitor.py >> \\
        /var/log/apify_budget_monitor.log 2>&1

Manual usage:
    python scripts/apify_budget_monitor.py
    python scripts/apify_budget_monitor.py --dry-run    # don't send Telegram
    python scripts/apify_budget_monitor.py --reset      # clear state file
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
import urllib.parse
import urllib.request
from pathlib import Path

# Allow running directly from a checkout.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:
    pass

DEFAULT_STATE_FILE = "/var/log/apify_budget_state.json"
THRESHOLDS_PCT = (50, 80, 95, 100)  # 100 = "over cap" alert


def _http_get_json(url: str, timeout: float = 10.0) -> dict | None:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception as e:
        sys.stderr.write(f"GET {url[:80]}... failed: {e}\n")
        return None


def _http_post(url: str, data: dict, timeout: float = 30.0) -> dict | None:
    encoded = urllib.parse.urlencode(data).encode("utf-8")
    req = urllib.request.Request(url, data=encoded, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception as e:
        sys.stderr.write(f"telegram POST failed: {e}\n")
        return None


def _send_telegram(token: str, owner: str, msg: str) -> bool:
    if not token or not owner:
        sys.stderr.write("Missing TELEGRAM_BOT_TOKEN or TELEGRAM_OWNER_ID\n")
        return False
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    result = _http_post(url, {"chat_id": owner, "text": msg})
    return bool(result and result.get("ok"))


def _fetch_apify_status(token: str) -> dict | None:
    """Hit /v2/users/me/limits. Return dict: usage_usd, cycle_start, cycle_end, plan_cap_usd."""
    if not token:
        return None
    payload = _http_get_json(
        "https://api.apify.com/v2/users/me/limits"
        f"?token={urllib.parse.quote(token, safe='')}"
    )
    if not payload:
        return None
    try:
        data = payload["data"]
        return {
            "usage_usd": float(data["current"]["monthlyUsageUsd"]),
            "cycle_start": data["monthlyUsageCycle"]["startAt"],
            "cycle_end": data["monthlyUsageCycle"]["endAt"],
            "plan_cap_usd": float(data.get("limits", {}).get("maxMonthlyUsageUsd", 0)),
        }
    except (KeyError, TypeError, ValueError) as e:
        sys.stderr.write(f"unexpected Apify payload shape: {e}\n")
        return None


def _load_state(path: str) -> dict:
    try:
        with open(path) as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def _save_state(path: str, state: dict) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(state, f, indent=2)
    os.replace(tmp, path)


def _alert_text(
    pct: float,
    usage: float,
    budget: float,
    cycle_end: str,
) -> str:
    bar = "OVER CAP" if pct >= 100 else f"{pct:.0f}% used"
    return (
        f"[Apify] Budget alert: {bar}\n"
        f"  used   : ${usage:.4f}\n"
        f"  budget : ${budget:.2f}/mo\n"
        f"  resets : {cycle_end[:10]}\n"
        + (
            "  STATUS : new actor runs are now BLOCKED until reset.\n"
            "           Lower scrape cadence or increase plan."
            if pct >= 100
            else "  Tip    : lower scrape cadence to stay within budget."
        )
    )


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument(
        "--state-file",
        default=os.getenv("APIFY_BUDGET_STATE_FILE", DEFAULT_STATE_FILE),
    )
    p.add_argument("--dry-run", action="store_true", help="Don't send Telegram.")
    p.add_argument("--reset", action="store_true", help="Clear state file and exit.")
    args = p.parse_args()

    if args.reset:
        try:
            os.unlink(args.state_file)
            print(f"removed {args.state_file}")
        except FileNotFoundError:
            print(f"{args.state_file} did not exist; nothing to reset")
        return 0

    token = os.getenv("APIFY_API_TOKEN", "")
    if not token:
        sys.stderr.write("APIFY_API_TOKEN missing — cannot check usage\n")
        return 2

    raw_budget = os.getenv("APIFY_MONTHLY_BUDGET_USD", "5").strip()
    try:
        budget = float(raw_budget) if raw_budget else 5.0
    except ValueError:
        budget = 5.0

    raw_headroom = os.getenv("APIFY_BUDGET_HEADROOM_USD", "0.10").strip()
    try:
        headroom = float(raw_headroom) if raw_headroom else 0.10
    except ValueError:
        headroom = 0.10

    cap = max(0.0, budget - headroom)
    if cap == 0:
        sys.stderr.write("Effective cap is $0 — nothing to monitor\n")
        return 0

    status = _fetch_apify_status(token)
    if not status:
        sys.stderr.write("Could not fetch Apify usage (API error)\n")
        return 3

    usage = status["usage_usd"]
    cycle_end = status["cycle_end"]
    pct = 100.0 * usage / cap

    state = _load_state(args.state_file)

    # Reset state when the monthly cycle rolls over.
    if state.get("cycle_end") != cycle_end:
        state = {"cycle_end": cycle_end, "alerted_thresholds": []}

    alerted = set(state.get("alerted_thresholds", []))
    new_alerts = [t for t in THRESHOLDS_PCT if pct >= t and t not in alerted]

    print(
        f"[{dt.datetime.now(dt.timezone.utc).isoformat()}] usage=${usage:.4f}/${cap:.4f} "
        f"({pct:.1f}%), already-alerted={sorted(alerted)}, new={new_alerts}"
    )

    if not new_alerts:
        return 0

    if args.dry_run:
        print(f"DRY RUN: would alert at thresholds {new_alerts}")
        return 0

    bot_token = os.getenv("TELEGRAM_BOT_TOKEN", "")
    owner = os.getenv("TELEGRAM_OWNER_ID", "")

    for t in new_alerts:
        msg = _alert_text(t, usage, budget, cycle_end)
        if _send_telegram(bot_token, owner, msg):
            alerted.add(t)
            print(f"alerted Telegram for threshold {t}%")
        else:
            sys.stderr.write(f"failed to alert for threshold {t}%\n")

    state["alerted_thresholds"] = sorted(alerted)
    _save_state(args.state_file, state)
    return 0


if __name__ == "__main__":
    sys.exit(main())
