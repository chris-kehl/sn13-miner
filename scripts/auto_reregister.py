#!/usr/bin/env python3
"""Auto re-register watchdog for a Bittensor miner hotkey.

Runs from cron every 5 minutes. Checks whether our hotkey is still registered
on the configured subnet, and if not, burn-registers it using the configured
coldkey wallet + password (from env var).

Safety rails (all enforced before any chain-state-modifying call):
    - Max N registrations per 24h window (state file)
    - Coldkey free-balance >= burn_cost + safety margin
    - Burn cost (in USD via CoinGecko) must be <= ceiling (default $5)
    - Owner-of-existing-UID check: if the hotkey is registered but to a
      DIFFERENT coldkey than ours, do NOT register. Just alert.
    - --dry-run flag skips the actual `burned_register` call.

Telegram alerts (via /opt/hermes-bot/.env -> TELEGRAM_BOT_TOKEN / _OWNER_ID):
    - [EVICTION DETECTED]  when hotkey not registered
    - [REREG SUCCESS]      when burned_register completes + chain confirms
    - [REREG FAILED]       when something went wrong (with reason)
    - [REREG RATE-LIMITED] when max-regs-per-day reached
    - [WATCHDOG ERROR]     when watchdog itself errors (chain unreachable, etc.)

Cron example (every 5 min):
    */5 * * * * /opt/hermes-bot/scripts/run_auto_reregister.sh \\
        >> /var/log/auto_reregister.log 2>&1

Manual usage:
    python scripts/auto_reregister.py --dry-run         # detect only, no reg
    python scripts/auto_reregister.py --status          # show current state
    python scripts/auto_reregister.py --reset           # clear state file
    python scripts/auto_reregister.py --force-alert     # send a test telegram
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
import time
import traceback
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Optional

# Allow direct invocation from a checkout.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:
    pass


DEFAULT_STATE_FILE = "/var/log/auto_reregister_state.json"
TAO_USD_FALLBACK = 320.0  # used if CoinGecko unreachable


def _utcnow_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _http_get_json(url: str, timeout: float = 10.0) -> Optional[dict]:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception as e:
        sys.stderr.write(f"[{_utcnow_iso()}] GET failed: {e}\n")
        return None


def _http_post(url: str, data: dict, timeout: float = 30.0) -> Optional[dict]:
    encoded = urllib.parse.urlencode(data).encode("utf-8")
    req = urllib.request.Request(url, data=encoded, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception as e:
        sys.stderr.write(f"[{_utcnow_iso()}] telegram POST failed: {e}\n")
        return None


def _send_telegram(token: str, owner: str, msg: str) -> bool:
    if not token or not owner:
        sys.stderr.write("Missing TELEGRAM_BOT_TOKEN or TELEGRAM_OWNER_ID\n")
        return False
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    result = _http_post(url, {"chat_id": owner, "text": msg})
    return bool(result and result.get("ok"))


def _fetch_tao_usd() -> float:
    payload = _http_get_json(
        "https://api.coingecko.com/api/v3/simple/price"
        "?ids=bittensor&vs_currencies=usd"
    )
    if not payload:
        return TAO_USD_FALLBACK
    try:
        return float(payload["bittensor"]["usd"])
    except (KeyError, TypeError, ValueError):
        return TAO_USD_FALLBACK


def _load_state(path: str) -> dict:
    try:
        with open(path) as fh:
            return json.load(fh)
    except (FileNotFoundError, json.JSONDecodeError):
        return {"registrations": []}


def _save_state(path: str, state: dict) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(state, fh, indent=2)
    os.replace(tmp, path)


def _regs_in_last_24h(state: dict) -> int:
    cutoff = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=24)
    count = 0
    for entry in state.get("registrations", []):
        try:
            ts = dt.datetime.fromisoformat(entry["timestamp"].replace("Z", "+00:00"))
            if ts >= cutoff:
                count += 1
        except (KeyError, ValueError):
            continue
    return count


def _bump_transient(state: dict, kind: str, threshold: int) -> bool:
    """Increment a transient-failure counter; return True only on the cycle that
    first crosses the alert threshold. Subsequent failures of the same kind stay
    log-only until recovery clears the counter.
    """
    tf = state.setdefault("transient_failures", {})
    rec = tf.setdefault(kind, {"count": 0, "first_seen_at": None, "alert_fired": False})
    rec["count"] = int(rec.get("count", 0)) + 1
    if rec["count"] == 1:
        rec["first_seen_at"] = _utcnow_iso()
    should_alert = (rec["count"] >= threshold) and not rec.get("alert_fired", False)
    if should_alert:
        rec["alert_fired"] = True
    return should_alert


def _clear_transient(state: dict, kind: str) -> Optional[dict]:
    """Reset transient counter on success; return the prior record only if an
    alert had been fired for it (so the caller can emit a RECOVERED message).
    """
    tf = state.get("transient_failures", {})
    rec = tf.get(kind)
    if not rec or rec.get("count", 0) == 0:
        return None
    prior = dict(rec)
    tf[kind] = {"count": 0, "first_seen_at": None, "alert_fired": False}
    return prior if prior.get("alert_fired") else None


def _eviction_state(state: dict) -> dict:
    """Return the (mutable) eviction-tracking sub-dict, initializing if absent."""
    return state.setdefault(
        "eviction",
        {
            "active": False,
            "started_at": None,
            "alert_fired": False,
            "last_failed_reason": None,
            "last_failed_at": None,
        },
    )


def _should_alert_eviction(state: dict) -> bool:
    """Mark an eviction in state; return True only on the cycle that first
    detects the eviction (so we don't spam Telegram every 5 minutes)."""
    ev = _eviction_state(state)
    if not ev.get("active"):
        ev["active"] = True
        ev["started_at"] = _utcnow_iso()
        ev["alert_fired"] = True
        ev["last_failed_reason"] = None
        ev["last_failed_at"] = None
        return True
    return False


def _should_alert_failed_reason(state: dict, reason: str) -> bool:
    """Dedupe [REREG FAILED] messages by reason within a single eviction
    episode. First occurrence of a reason alerts; same reason next cycle does
    not. A different reason alerts again."""
    ev = _eviction_state(state)
    if ev.get("last_failed_reason") == reason:
        return False
    ev["last_failed_reason"] = reason
    ev["last_failed_at"] = _utcnow_iso()
    return True


def _clear_eviction(state: dict) -> Optional[dict]:
    """Reset eviction tracking on confirmed registration. Returns the prior
    record only if an eviction alert had been fired (caller can emit a
    [REREG RESOLVED] message)."""
    ev = state.get("eviction")
    if not ev or not ev.get("active"):
        return None
    prior = dict(ev)
    state["eviction"] = {
        "active": False,
        "started_at": None,
        "alert_fired": False,
        "last_failed_reason": None,
        "last_failed_at": None,
    }
    return prior if prior.get("alert_fired") else None


def _query_burn_cost_tao(subtensor, netuid: int) -> Optional[float]:
    """Return burn cost for the given subnet in TAO.

    Tries (in order) the chain's direct storage query, then the dynamic-info
    object, then the legacy ``get_subnet_burn_cost`` API. The bittensor library
    has shipped multiple signatures for ``get_subnet_burn_cost`` over the past
    year (some versions ignore the netuid kwarg and return a global value that
    is orders of magnitude off), so the direct chain query is the source of
    truth.
    """
    # Method 1: direct chain storage (authoritative).
    try:
        raw = subtensor.query_subtensor("Burn", params=[netuid])
        if raw is not None and hasattr(raw, "value"):
            return float(raw.value) / 1e9  # RAO -> TAO
    except Exception as e:
        _log(f"query_subtensor Burn failed: {e}")

    # Method 2: DynamicInfo / subnet() — works on bt >= 9.x.
    try:
        si = subtensor.subnet(netuid=netuid)
        burn = getattr(si, "burn", None)
        if burn is not None:
            if hasattr(burn, "tao"):
                return float(burn.tao)
            return float(burn)
    except Exception as e:
        _log(f"subnet().burn failed: {e}")

    # Method 3: legacy API — handle both signatures and balance/float return.
    try:
        try:
            bc = subtensor.get_subnet_burn_cost(netuid=netuid)
        except TypeError:
            bc = subtensor.get_subnet_burn_cost()
        if bc is None:
            return None
        if hasattr(bc, "tao"):
            return float(bc.tao)
        return float(bc)
    except Exception as e:
        _log(f"get_subnet_burn_cost (fallback) failed: {e}")
        return None


def _record_registration(state: dict, hotkey_ss58: str, success: bool, detail: str) -> None:
    state.setdefault("registrations", []).append({
        "timestamp": _utcnow_iso(),
        "hotkey_ss58": hotkey_ss58,
        "success": success,
        "detail": detail,
    })
    # Keep last 100 entries.
    state["registrations"] = state["registrations"][-100:]


def _log(msg: str) -> None:
    sys.stdout.write(f"[{_utcnow_iso()}] {msg}\n")
    sys.stdout.flush()


def _hotkey_owner_on_subnet(subtensor, hotkey_ss58: str, netuid: int) -> Optional[str]:
    """Return the coldkey ss58 that owns this hotkey on this subnet, or None."""
    try:
        mg = subtensor.metagraph(netuid=netuid)
    except Exception as e:
        _log(f"metagraph fetch failed: {e}")
        return None
    try:
        # Locate UID for our hotkey
        for uid, hk in enumerate(mg.hotkeys):
            if hk == hotkey_ss58:
                return mg.coldkeys[uid]
    except Exception as e:
        _log(f"metagraph hotkey/coldkey iteration failed: {e}")
    return None


def run(args: argparse.Namespace) -> int:
    # --- Configuration ---
    enabled = os.environ.get("AUTO_REREG_ENABLED", "false").lower() in ("1", "true", "yes")
    wallet_name = os.environ.get("AUTO_REREG_WALLET_NAME", "validator")
    hotkey_name = os.environ.get("AUTO_REREG_HOTKEY_NAME", "")
    netuid = int(os.environ.get("AUTO_REREG_NETUID", "13"))
    password_env = os.environ.get("AUTO_REREG_COLDKEY_PASSWORD_ENV", "")
    # Optional comma-separated list of additional password env vars to try
    # if the primary fails. Useful as a defense against a single secret being
    # corrupted/swapped.
    password_fallback_envs = [
        s.strip() for s in os.environ.get("AUTO_REREG_COLDKEY_PASSWORD_FALLBACK_ENVS", "").split(",")
        if s.strip()
    ]
    max_regs_per_day = int(os.environ.get("AUTO_REREG_MAX_REGS_PER_DAY", "3"))
    min_balance_tao = float(os.environ.get("AUTO_REREG_MIN_BALANCE_TAO", "0.001"))
    burn_ceiling_usd = float(os.environ.get("AUTO_REREG_BURN_CEILING_USD", "5.00"))
    wallet_path = os.environ.get("AUTO_REREG_WALLET_PATH", "/root/.bittensor/wallets")
    state_file = os.environ.get("AUTO_REREG_STATE_FILE", DEFAULT_STATE_FILE)
    dry_run = args.dry_run or os.environ.get("AUTO_REREG_DRY_RUN", "false").lower() in ("1", "true", "yes")

    bot_token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    owner_id = os.environ.get("TELEGRAM_OWNER_ID", "")
    label = os.environ.get("AUTO_REREG_LABEL", "miner")  # e.g. "VPS1", "VPS2"
    # Tolerate transient RPC errors: only alert after N consecutive failures
    # (default 6 at 5-min cadence = 30 min outage).
    transient_threshold = int(os.environ.get("AUTO_REREG_TRANSIENT_ALERT_THRESHOLD", "6"))

    _log(f"label={label} wallet={wallet_name} hotkey={hotkey_name} netuid={netuid} dry_run={dry_run} enabled={enabled}")

    if not hotkey_name:
        _log("AUTO_REREG_HOTKEY_NAME not set; aborting")
        return 2
    if not enabled and not args.status and not args.force_alert:
        _log("AUTO_REREG_ENABLED is not true; aborting (use --status to inspect anyway)")
        return 3

    if args.force_alert:
        msg = f"[{label}] [WATCHDOG TEST] auto_reregister.py reachable, telegram OK ({_utcnow_iso()})"
        ok = _send_telegram(bot_token, owner_id, msg)
        _log(f"force-alert sent ok={ok}")
        return 0

    # --- Resolve local wallet ---
    try:
        import bittensor as bt
    except ImportError as e:
        _log(f"bittensor import failed: {e}")
        return 4

    wallet = bt.Wallet(name=wallet_name, hotkey=hotkey_name, path=wallet_path)
    try:
        coldkeypub = wallet.coldkeypub.ss58_address
        hotkey_pub = wallet.hotkey.ss58_address
    except Exception as e:
        _log(f"failed to read wallet pubkeys: {e}")
        _send_telegram(
            bot_token, owner_id,
            f"[{label}] [WATCHDOG ERROR] cannot read wallet pubkeys: {e}",
        )
        return 5
    _log(f"local coldkey={coldkeypub[:8]}...{coldkeypub[-6:]} hotkey={hotkey_pub[:8]}...{hotkey_pub[-6:]}")

    state = _load_state(state_file)

    # --- Connect to subtensor + check registration ---
    # Transient finney RPC flaps happen routinely. Only alert if N consecutive
    # cycles fail (configurable via AUTO_REREG_TRANSIENT_ALERT_THRESHOLD).
    try:
        subtensor = bt.Subtensor(network="finney")
    except Exception as e:
        _log(f"subtensor connect failed: {e}")
        if _bump_transient(state, "subtensor_connect", transient_threshold):
            first = state["transient_failures"]["subtensor_connect"].get("first_seen_at")
            _send_telegram(
                bot_token, owner_id,
                f"[{label}] [WATCHDOG ERROR] subtensor unreachable for "
                f"{transient_threshold} consecutive cycles (since {first}): {e}",
            )
        _save_state(state_file, state)
        return 6

    try:
        registered = subtensor.is_hotkey_registered_on_subnet(hotkey_ss58=hotkey_pub, netuid=netuid)
    except Exception as e:
        _log(f"is_hotkey_registered_on_subnet failed: {e}")
        if _bump_transient(state, "is_registered_query", transient_threshold):
            first = state["transient_failures"]["is_registered_query"].get("first_seen_at")
            _send_telegram(
                bot_token, owner_id,
                f"[{label}] [WATCHDOG ERROR] is_hotkey_registered_on_subnet failed "
                f"for {transient_threshold} consecutive cycles (since {first}): {e}",
            )
        _save_state(state_file, state)
        return 7

    # Both RPC calls succeeded — send recovery messages for any prior outages.
    for kind in ("subtensor_connect", "is_registered_query"):
        prior = _clear_transient(state, kind)
        if prior:
            _send_telegram(
                bot_token, owner_id,
                f"[{label}] [WATCHDOG RECOVERED] {kind} ok again "
                f"(was failing for {prior.get('count')} cycles since {prior.get('first_seen_at')})",
            )

    if registered:
        owner = _hotkey_owner_on_subnet(subtensor, hotkey_pub, netuid)
        if owner is None:
            _log("registered but cannot determine owner; treating as OK (will re-check next cycle)")
            return 0
        if owner != coldkeypub:
            _log(f"hotkey registered to DIFFERENT coldkey ({owner}); refusing to re-register")
            _send_telegram(
                bot_token, owner_id,
                f"[{label}] [WATCHDOG WARN] hotkey {hotkey_pub} registered to "
                f"{owner} (not our {coldkeypub}); refusing to re-register, manual review needed",
            )
            return 8
        _log("hotkey REGISTERED + owner-match OK")
        # If we were previously tracking an eviction, send a one-time resolved
        # notification and clear the state.
        prior_ev = _clear_eviction(state)
        if prior_ev is not None:
            _send_telegram(
                bot_token, owner_id,
                f"[{label}] [REREG RESOLVED] hotkey {hotkey_pub} back on netuid={netuid} "
                f"(was evicted since {prior_ev.get('started_at')})",
            )
        _save_state(state_file, state)
        if args.status:
            mg = subtensor.metagraph(netuid=netuid)
            for uid, hk in enumerate(mg.hotkeys):
                if hk == hotkey_pub:
                    _log(f"status: uid={uid} incentive={float(mg.I[uid]):.6e} emission={float(mg.emission[uid]):.6f}")
                    break
        return 0

    # --- Eviction detected ---
    _log("EVICTION DETECTED: hotkey is NOT registered on subnet")
    # Only alert once per eviction episode (dedupe across the 5-min cron tick).
    if _should_alert_eviction(state):
        _send_telegram(
            bot_token, owner_id,
            f"[{label}] [EVICTION DETECTED] hotkey {hotkey_pub} no longer on netuid={netuid}; initiating reregister",
        )

    # Rate-limit check
    recent = _regs_in_last_24h(state)
    if recent >= max_regs_per_day:
        _log(f"rate-limited: {recent} regs in last 24h (max {max_regs_per_day})")
        if _should_alert_failed_reason(state, f"rate-limited:{recent}"):
            _send_telegram(
                bot_token, owner_id,
                f"[{label}] [REREG RATE-LIMITED] {recent} regs in last 24h; manual intervention required",
            )
        _save_state(state_file, state)
        return 9

    # Read burn cost + balance. Uses the direct chain storage query rather
    # than ``get_subnet_burn_cost`` (whose return value has differed by
    # ~6-7 orders of magnitude across bittensor versions).
    burn_tao = _query_burn_cost_tao(subtensor, netuid)
    if burn_tao is None:
        _log("all burn-cost methods returned None")
        if _should_alert_failed_reason(state, "burn-cost-unreadable"):
            _send_telegram(
                bot_token, owner_id,
                f"[{label}] [REREG FAILED] cannot read burn cost from chain",
            )
        _save_state(state_file, state)
        return 10

    tao_usd = _fetch_tao_usd()
    burn_usd = burn_tao * tao_usd
    _log(f"burn_cost={burn_tao} TAO (${burn_usd:.4f} at ${tao_usd}/TAO)")

    if burn_usd > burn_ceiling_usd:
        _log(f"burn cost ${burn_usd:.4f} > ceiling ${burn_ceiling_usd}; refusing")
        # Round the cost so the dedupe key only changes if the cost moves
        # materially (e.g. dollars), not every cycle on minor price drift.
        reason = f"burn-ceiling:${round(burn_usd)}"
        if _should_alert_failed_reason(state, reason):
            _send_telegram(
                bot_token, owner_id,
                f"[{label}] [REREG FAILED] burn cost ${burn_usd:.2f} exceeds ceiling ${burn_ceiling_usd:.2f}",
            )
        _save_state(state_file, state)
        return 11

    try:
        balance = float(subtensor.get_balance(coldkeypub))
    except Exception as e:
        _log(f"get_balance failed: {e}")
        balance = 0.0
    needed = burn_tao + min_balance_tao
    _log(f"coldkey_balance={balance} TAO; needed={needed}")
    if balance < needed:
        if _should_alert_failed_reason(state, "insufficient-balance"):
            _send_telegram(
                bot_token, owner_id,
                f"[{label}] [REREG FAILED] coldkey balance {balance} TAO < needed {needed:.4f} TAO",
            )
        _save_state(state_file, state)
        return 12

    if dry_run:
        _log("DRY RUN: would call burned_register here")
        _send_telegram(
            bot_token, owner_id,
            f"[{label}] [DRY RUN] would re-register {hotkey_pub} for {burn_tao} TAO (${burn_usd:.4f})",
        )
        _record_registration(state, hotkey_pub, success=False, detail="dry-run")
        _save_state(state_file, state)
        return 0

    # --- Unlock coldkey using stored password ---
    # Try the primary env first, then any configured fallbacks. This guards
    # against a single secret being typo'd / swapped / shell-mangled.
    candidate_envs = [password_env] + password_fallback_envs
    candidate_envs = [e for e in candidate_envs if e]
    if not candidate_envs:
        _log("no coldkey password env vars configured; cannot unlock")
        if _should_alert_failed_reason(state, "password-env-unset"):
            _send_telegram(
                bot_token, owner_id,
                f"[{label}] [REREG FAILED] no password env vars configured",
            )
        _save_state(state_file, state)
        return 13

    # The Rust-backed bittensor_wallet 4.x ignores `Wallet.get_coldkey(password=...)`
    # kwargs. To make ``wallet.get_coldkey()`` (and downstream calls like
    # ``subtensor.burned_register``) work non-interactively, the password must
    # be planted in bittensor's internal cache via ``keyfile.save_password_to_env``.
    # We use ``Keyfile.get_keypair(password=...)`` for the explicit decryption test
    # (which DOES honor the kwarg), and only call ``save_password_to_env`` once
    # we know the password is correct.
    keyfile = wallet.coldkey_file

    unlocked_via = None
    last_unlock_err: Optional[Exception] = None
    last_unlock_err_kind = "none"
    for env_name in candidate_envs:
        candidate = os.environ.get(env_name, "")
        if not candidate:
            _log(f"password env {env_name} not set; skipping")
            last_unlock_err_kind = "empty"
            continue
        # Verify decryption via Keyfile.get_keypair (honors password kwarg)
        try:
            kp = keyfile.get_keypair(password=candidate)
        except Exception as e:
            _log(f"unlock via {env_name} failed: {type(e).__name__}")
            last_unlock_err = e
            last_unlock_err_kind = type(e).__name__
            continue
        try:
            ck_ss58 = kp.ss58_address
        except Exception as e:
            _log(f"unlock via {env_name} returned but ss58 access raised: {e}")
            last_unlock_err = e
            last_unlock_err_kind = type(e).__name__
            continue
        if ck_ss58 != coldkeypub:
            _log(f"unlock via {env_name}: ss58 mismatch ({ck_ss58} vs {coldkeypub}); trying next")
            last_unlock_err_kind = "ss58-mismatch"
            continue
        # Password verified — plant it in bittensor's internal cache so
        # downstream wallet.get_coldkey() and burned_register() can decrypt
        # without interactive prompt.
        try:
            keyfile.save_password_to_env(candidate)
        except Exception as e:
            _log(f"save_password_to_env failed: {e}")
            last_unlock_err = e
            last_unlock_err_kind = type(e).__name__
            continue
        try:
            wallet.get_coldkey()
        except Exception as e:
            _log(f"wallet.get_coldkey() post-plant failed: {e}")
            last_unlock_err = e
            last_unlock_err_kind = type(e).__name__
            continue
        unlocked_via = env_name
        _log(f"coldkey unlocked via {env_name}")
        break

    if unlocked_via is None:
        reason = f"unlock-exhausted:{last_unlock_err_kind}"
        _log(f"all {len(candidate_envs)} candidate password envs failed: {candidate_envs}")
        if _should_alert_failed_reason(state, reason):
            attempted = ",".join(candidate_envs)
            _send_telegram(
                bot_token, owner_id,
                f"[{label}] [REREG FAILED] coldkey unlock failed for all candidates "
                f"({attempted}); last_error={last_unlock_err_kind}",
            )
        _save_state(state_file, state)
        return 15

    # --- Do the burned_register ---
    _log("calling subtensor.burned_register ...")
    try:
        success = subtensor.burned_register(
            wallet=wallet,
            netuid=netuid,
            wait_for_inclusion=True,
            wait_for_finalization=True,
        )
    except Exception as e:
        _log(f"burned_register raised: {e}\n{traceback.format_exc()}")
        if _should_alert_failed_reason(state, f"burned-register-exc:{type(e).__name__}"):
            _send_telegram(
                bot_token, owner_id,
                f"[{label}] [REREG FAILED] burned_register exception: {type(e).__name__}: {e}",
            )
        _record_registration(state, hotkey_pub, success=False, detail=f"exc:{type(e).__name__}")
        _save_state(state_file, state)
        return 16

    if not success:
        _log("burned_register returned False")
        if _should_alert_failed_reason(state, "burned-register-returned-false"):
            _send_telegram(
                bot_token, owner_id,
                f"[{label}] [REREG FAILED] burned_register returned False",
            )
        _record_registration(state, hotkey_pub, success=False, detail="returned-false")
        _save_state(state_file, state)
        return 17

    # Verify by re-checking chain
    time.sleep(6)
    try:
        confirmed = subtensor.is_hotkey_registered_on_subnet(hotkey_ss58=hotkey_pub, netuid=netuid)
    except Exception as e:
        _log(f"post-reg verification failed: {e}")
        confirmed = None

    if confirmed:
        new_uid = None
        try:
            mg = subtensor.metagraph(netuid=netuid)
            for uid, hk in enumerate(mg.hotkeys):
                if hk == hotkey_pub:
                    new_uid = uid
                    break
        except Exception as e:
            _log(f"post-reg metagraph fetch failed: {e}")
        _log(f"REGISTRATION SUCCESS uid={new_uid}")
        _send_telegram(
            bot_token, owner_id,
            f"[{label}] [REREG SUCCESS] hotkey {hotkey_pub} registered; new uid={new_uid}; "
            f"cost {burn_tao} TAO (${burn_usd:.4f})",
        )
        _record_registration(state, hotkey_pub, success=True, detail=f"uid={new_uid} burn={burn_tao}")
        # Eviction episode is over — clear tracking ([REREG SUCCESS] already covers resolution).
        _clear_eviction(state)
        _save_state(state_file, state)
        return 0
    else:
        _log("burned_register reported success but chain still shows unregistered")
        if _should_alert_failed_reason(state, "chain-unconfirmed"):
            _send_telegram(
                bot_token, owner_id,
                f"[{label}] [REREG FAILED] burned_register OK but chain still shows unregistered",
            )
        _record_registration(state, hotkey_pub, success=False, detail="chain-unconfirmed")
        _save_state(state_file, state)
        return 18


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--dry-run", action="store_true", help="detect but never call burned_register")
    p.add_argument("--status", action="store_true", help="report current registration state")
    p.add_argument("--reset", action="store_true", help="clear state file")
    p.add_argument("--force-alert", action="store_true", help="send a test telegram alert")
    args = p.parse_args()

    state_file = os.environ.get("AUTO_REREG_STATE_FILE", DEFAULT_STATE_FILE)
    if args.reset:
        try:
            os.remove(state_file)
            _log(f"removed state file {state_file}")
        except FileNotFoundError:
            _log(f"state file {state_file} not present")
        return 0

    try:
        return run(args)
    except Exception as e:
        _log(f"top-level exception: {e}\n{traceback.format_exc()}")
        bot_token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
        owner_id = os.environ.get("TELEGRAM_OWNER_ID", "")
        label = os.environ.get("AUTO_REREG_LABEL", "miner")
        _send_telegram(
            bot_token, owner_id,
            f"[{label}] [WATCHDOG ERROR] top-level exception: {type(e).__name__}: {e}",
        )
        return 99


if __name__ == "__main__":
    sys.exit(main())
