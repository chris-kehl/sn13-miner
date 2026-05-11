#!/usr/bin/env python3
"""CLI helper to inspect Apify monthly usage from the same env the miner uses.

Loads APIFY_API_TOKEN from .env (or the existing environment) and prints the
current monthly usage in USD, the configured budget, and how much headroom is
left. Returns a non-zero exit code if usage is above the configured cap.

Usage:
    python scripts/apify_usage.py
    python scripts/apify_usage.py --json          # machine-readable output
    python scripts/apify_usage.py --token TOKEN   # override .env token
    python scripts/apify_usage.py --budget 32     # override budget for this run
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

# Allow running this script directly from a checkout without `pip install -e .`.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# Read .env for APIFY_API_TOKEN before importing scraping.apify (which calls
# load_dotenv at import time but defers to whatever is already in env).
try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:
    pass


def _format_dollars(v: float | None) -> str:
    return "unknown" if v is None else f"${v:.4f}"


def main() -> int:
    p = argparse.ArgumentParser(description="Inspect Apify monthly usage.")
    p.add_argument("--token", help="Override APIFY_API_TOKEN for this invocation.")
    p.add_argument(
        "--budget",
        type=float,
        help="Override APIFY_MONTHLY_BUDGET_USD for this invocation.",
    )
    p.add_argument(
        "--json",
        action="store_true",
        help="Emit machine-readable JSON instead of human text.",
    )
    args = p.parse_args()

    if args.token:
        os.environ["APIFY_API_TOKEN"] = args.token
    if args.budget is not None:
        os.environ["APIFY_MONTHLY_BUDGET_USD"] = str(args.budget)

    # Import lazily so --help works even if scraping.apify deps are missing.
    from scraping.apify import (  # noqa: E402
        ApifyBudgetGuard,
        _fetch_apify_monthly_usage,
    )

    token = os.getenv("APIFY_API_TOKEN", "")
    if not token:
        print("error: APIFY_API_TOKEN not set in env / .env", file=sys.stderr)
        return 2

    usage = _fetch_apify_monthly_usage(token)

    guard = ApifyBudgetGuard(api_token=token)
    cap = guard.effective_budget_usd
    over = usage is not None and usage >= cap

    payload = {
        "usage_usd": usage,
        "budget_usd": guard.budget_usd,
        "headroom_usd": guard.headroom_usd,
        "effective_cap_usd": cap,
        "over_cap": bool(over),
        "disabled": guard.disabled,
    }

    if args.json:
        print(json.dumps(payload, indent=2))
        return 1 if over else 0

    print(f"  Apify monthly usage : {_format_dollars(usage)}")
    print(f"  Configured budget    : ${guard.budget_usd:.2f}/mo")
    print(f"  Headroom (safety)    : ${guard.headroom_usd:.2f}")
    print(f"  Effective cap        : ${cap:.4f}")
    if usage is not None:
        if cap > 0:
            pct = 100.0 * usage / cap
            print(f"  Used vs cap          : {pct:.1f}%")
        if over:
            print("  STATUS               : OVER CAP — new actor runs blocked")
        elif usage >= 0.80 * cap:
            print("  STATUS               : >=80% — approaching cap")
        else:
            print("  STATUS               : OK")
    else:
        print("  STATUS               : usage unavailable (Apify API error)")
    if guard.disabled:
        print(
            "  WARNING              : APIFY_BUDGET_CHECK_DISABLED is set — "
            "guard is bypassed!"
        )
    return 1 if over else 0


if __name__ == "__main__":
    sys.exit(main())
