"""
data_clawd — SN13 Miner Monitor & Auto-Improvement Agent
Runs every 30 minutes via cron. Reads metagraph for scores, parses logs for
validator feedback, updates scraping config to maximize rewards.
"""

import sys
import os
import json
import re
import datetime as dt
import subprocess
from pathlib import Path
from collections import Counter, defaultdict

# Add the parent directory to path for imports
sys.path.insert(0, str(Path(__file__).parent.parent))
os.chdir(Path(__file__).parent.parent)

import urllib.request
import bittensor as bt

# ── Config ────────────────────────────────────────────────────────────────────
# Load from environment variables or use defaults
HOTKEY    = os.getenv("MINER_HOTKEY", "")
NETUID    = int(os.getenv("MINER_NETUID", "13"))
DB_PATH   = os.getenv("MINER_DB_PATH", str(Path.home() / "SqliteMinerStorage.sqlite"))
LOG_PATH  = Path(os.getenv("MINER_LOG_PATH", str(Path.home() / ".pm2/logs/sn13-miner-out.log")))
ERR_PATH  = Path(os.getenv("MINER_ERR_PATH", str(Path.home() / ".pm2/logs/sn13-miner-error.log")))
CFG_PATH  = Path(os.getenv("MINER_CFG_PATH", str(Path(__file__).parent.parent / "scraping/config/scraping_config.json")))
REPORT_DIR = Path("/Volumes/myDrive/AI/sn13-miner/reports")
REPORT_DIR.mkdir(parents=True, exist_ok=True)

# All desirability-1.0 Reddit labels
HIGH_VALUE_REDDIT = [
    "r/Bitcoin", "r/BitcoinCash", "r/Bittensor_", "r/Btc",
    "r/Cryptocurrency", "r/Cryptomarkets", "r/worldnews", "r/politics",
    "r/worldpolitics", "r/WallstreetBets", "r/EthereumClassic",
    "r/Ethtrader", "r/Filecoin", "r/Monero", "r/Polkadot", "r/Solana",
    "r/ethereum", "r/CryptoTechnology", "r/defi", "r/investing",
    "r/stocks", "r/Economics", "r/geopolitics", "r/technology",
    "r/artificial", "r/MachineLearning", "r/singularity",
    "r/Superstonk", "r/CryptoCurrency",
]

# All desirability-1.0 X hashtags
HIGH_VALUE_X = [
    "#bitcoin", "#bitcoiner", "#bitcoinnews", "#btc", "#crypto",
    "#defi", "#decentralizedfinance", "#tao", "#Israel", "#Ukraine",
    "#Trump", "#Harris", "#macrocosmos", "#MacrocosmosAI",
    "#bittensor", "#cryptocurrency", "#ethereum", "#solana",
    "#web3", "#ai", "#artificialintelligence",
]

# ── Helpers ───────────────────────────────────────────────────────────────────

def log(msg: str):
    ts = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"[{ts}] {msg}")


def read_tail(path: Path, lines: int = 500) -> list[str]:
    try:
        result = subprocess.run(
            ["tail", "-n", str(lines), str(path)],
            capture_output=True, text=True
        )
        return result.stdout.splitlines()
    except Exception:
        return []


def get_db_stats() -> dict:
    try:
        import sqlite3
        conn = sqlite3.connect(DB_PATH)
        cur = conn.cursor()
        cur.execute("SELECT source, COUNT(*), SUM(contentSizeBytes) FROM DataEntity GROUP BY source")
        rows = cur.fetchall()
        conn.close()
        source_map = {1: "Reddit", 2: "X/Twitter"}
        return {source_map.get(r[0], f"Unknown({r[0]})"): {"count": r[1], "bytes": r[2]} for r in rows}
    except Exception as e:
        return {"error": str(e)}


def get_metagraph_stats() -> dict:
    if not HOTKEY:
        return {"error": "MINER_HOTKEY environment variable not set"}
    try:
        sub = bt.subtensor(network="finney")
        meta = sub.metagraph(netuid=NETUID)
        if HOTKEY in meta.hotkeys:
            uid = meta.hotkeys.index(HOTKEY)
            incentive = float(meta.I[uid])
            stake     = float(meta.S[uid])
            emission  = float(meta.E[uid])
            rank      = sorted(meta.I.tolist(), reverse=True).index(incentive) + 1
            total     = len(meta.hotkeys)
            return {
                "uid": uid, "incentive": incentive, "stake": stake,
                "emission": emission, "rank": rank, "total_miners": total,
                "block": int(meta.block),
            }
        return {"error": "hotkey not found in metagraph"}
    except Exception as e:
        return {"error": str(e)}


def check_apify_status() -> dict:
    """Returns whether Apify has available credits this month."""
    try:
        token = os.getenv("APIFY_API_TOKEN", "")
        if not token:
            return {"available": False, "reason": "no token"}
        url = f"https://api.apify.com/v2/users/me?token={token}"
        with urllib.request.urlopen(url, timeout=10) as resp:
            data = json.loads(resp.read())
        plan = data.get("data", data).get("plan", {})
        monthly_limit = plan.get("maxMonthlyUsageUsd", 0)
        pricing = plan.get("planPricing", {})
        # Check if any actor is disabled due to limit
        disabled = any(
            v == "Monthly usage hard limit exceeded"
            for v in pricing.values()
            if isinstance(v, str)
        )
        return {
            "available": not disabled,
            "monthly_limit_usd": monthly_limit,
            "exhausted": disabled,
        }
    except Exception as e:
        return {"available": False, "reason": str(e)}


def x_scraper_in_config(cfg: dict) -> bool:
    return any(sc["scraper_id"] == "X.apidojo" for sc in cfg["scraper_configs"])


def add_x_scraper(cfg: dict) -> dict:
    if not x_scraper_in_config(cfg):
        cfg["scraper_configs"].append({
            "scraper_id": "X.apidojo",
            "cadence_seconds": 300,
            "labels_to_scrape": [{
                "label_choices": [
                    "#bitcoin", "#bitcoiner", "#bitcoinnews", "#btc", "#crypto",
                    "#defi", "#decentralizedfinance", "#tao", "#Israel", "#Ukraine",
                    "#Trump", "#Harris", "#macrocosmos", "#MacrocosmosAI",
                    "#bittensor", "#cryptocurrency", "#ethereum", "#solana",
                    "#web3", "#ai", "#artificialintelligence"
                ],
                "max_data_entities": 75
            }]
        })
    return cfg


def remove_x_scraper(cfg: dict) -> dict:
    cfg["scraper_configs"] = [
        sc for sc in cfg["scraper_configs"] if sc["scraper_id"] != "X.apidojo"
    ]
    return cfg


def parse_log_feedback(lines: list[str]) -> dict:
    """Extract job win/fail counts, rate-limit hits, scrape volumes by label."""
    jobs_won     = 0
    jobs_failed  = 0
    jobs_nodata  = 0
    rate_limits  = 0
    label_counts = Counter()
    errors       = []

    for line in lines:
        if "Successfuly resynced" in line or "Successfully submitted" in line:
            jobs_won += 1
        elif "Failed to submit" in line or "HTTPStatusError" in line:
            if "409" not in line:   # 409 = already submitted, not a real failure
                jobs_failed += 1
                errors.append(line[-120:])
        elif "scraper returned no data" in line:
            jobs_nodata += 1
        elif "Rate limited" in line:
            rate_limits += 1
        # "Completed scrape for subreddit bitcoin. Scraped 100 items"
        m = re.search(r"Completed scrape for subreddit (\S+)\.\s+Scraped (\d+)", line)
        if m:
            label_counts[f"r/{m.group(1)}"] += int(m.group(2))

    return {
        "jobs_won": jobs_won,
        "jobs_failed": jobs_failed,
        "jobs_nodata": jobs_nodata,
        "rate_limits": rate_limits,
        "top_labels": label_counts.most_common(10),
        "recent_errors": errors[-5:],
    }


def load_config() -> dict:
    return json.loads(CFG_PATH.read_text())


def save_config(cfg: dict):
    CFG_PATH.write_text(json.dumps(cfg, indent=4))


def get_reddit_labels(cfg: dict) -> list[str]:
    for sc in cfg["scraper_configs"]:
        if sc["scraper_id"] == "Reddit.json":
            return sc["labels_to_scrape"][0]["label_choices"]
    return []


def get_x_labels(cfg: dict) -> list[str]:
    for sc in cfg["scraper_configs"]:
        if sc["scraper_id"] == "X.apidojo":
            return sc["labels_to_scrape"][0]["label_choices"]
    return []


def set_reddit_cadence(cfg: dict, seconds: int) -> dict:
    for sc in cfg["scraper_configs"]:
        if sc["scraper_id"] == "Reddit.json":
            sc["cadence_seconds"] = seconds
    return cfg


def ensure_all_desirable_labels(cfg: dict) -> tuple[dict, list[str]]:
    """Add any missing high-value labels. Return updated config + list of additions."""
    changes = []
    reddit_labels = get_reddit_labels(cfg)
    reddit_lower  = [l.lower() for l in reddit_labels]
    for label in HIGH_VALUE_REDDIT:
        if label.lower() not in reddit_lower:
            reddit_labels.append(label)
            changes.append(f"+ Reddit: {label}")

    x_labels = get_x_labels(cfg)
    x_lower  = [l.lower() for l in x_labels]
    for label in HIGH_VALUE_X:
        if label.lower() not in x_lower:
            x_labels.append(label)
            changes.append(f"+ X: {label}")

    for sc in cfg["scraper_configs"]:
        if sc["scraper_id"] == "Reddit.json":
            sc["labels_to_scrape"][0]["label_choices"] = reddit_labels
        elif sc["scraper_id"] == "X.apidojo":
            sc["labels_to_scrape"][0]["label_choices"] = x_labels
    return cfg, changes


def tune_cadences(cfg: dict, rate_limits: int, db_stats: dict) -> tuple[dict, list[str]]:
    """Back off Reddit cadence if rate-limited; speed up if clean."""
    changes = []
    current = next(
        (sc["cadence_seconds"] for sc in cfg["scraper_configs"] if sc["scraper_id"] == "Reddit.json"),
        45
    )
    if rate_limits > 20 and current < 90:
        new_cadence = min(current + 15, 90)
        cfg = set_reddit_cadence(cfg, new_cadence)
        changes.append(f"Reddit cadence: {current}s → {new_cadence}s (rate limits: {rate_limits})")
    elif rate_limits < 3 and current > 30:
        new_cadence = max(current - 10, 30)
        cfg = set_reddit_cadence(cfg, new_cadence)
        changes.append(f"Reddit cadence: {current}s → {new_cadence}s (rate limits low: {rate_limits})")
    return cfg, changes


def restart_miner():
    subprocess.run(["pm2", "restart", "sn13-miner"], capture_output=True)
    log("Restarted sn13-miner via pm2.")


def run_s3_validation() -> dict:
    """Run S3 validation test and return results."""
    try:
        # Import the validation test module
        sys.path.insert(0, str(Path(__file__).parent))
        from s3_validation_test import (
            load_scraping_config, analyze_database, check_scraping_config_coverage,
            simulate_validation_metrics, calculate_effective_size
        )
        
        # Load configuration
        config = load_scraping_config(str(CFG_PATH))
        if not config:
            return {"error": "Could not load scraping configuration"}
        
        # Analyze database
        db_stats, label_stats = analyze_database(DB_PATH)
        if db_stats is None:
            return {"error": "Could not analyze database"}
        
        # Check coverage
        coverage = check_scraping_config_coverage(config)
        
        # Simulate validation metrics
        validation_metrics = simulate_validation_metrics(db_stats, label_stats)
        
        # Calculate effective size
        avg_job_coverage = (coverage.get('reddit_coverage', 0) + coverage.get('x_coverage', 0)) / 2 if coverage else 0
        effective_size = calculate_effective_size(db_stats, avg_job_coverage * 100)
        
        # Determine issues
        issues = []
        if validation_metrics.get("duplicate_rate", 0) > 5.0:
            issues.append(f"High duplicate rate: {validation_metrics.get('duplicate_rate', 0):.1f}%")
        if validation_metrics.get("job_match_rate", 0) < 95.0:
            issues.append(f"Low job match rate: {validation_metrics.get('job_match_rate', 0):.1f}%")
        if validation_metrics.get("scraper_success_rate", 0) < 80.0:
            issues.append(f"Low scraper success rate: {validation_metrics.get('scraper_success_rate', 0):.1f}%")
        if avg_job_coverage < 0.8:
            issues.append(f"Low job coverage: {avg_job_coverage*100:.1f}%")
        
        return {
            "total_entities": sum([s.get("count", 0) for s in db_stats.values()]),
            "reddit_coverage": coverage.get('reddit_coverage', 0) if coverage else 0,
            "x_coverage": coverage.get('x_coverage', 0) if coverage else 0,
            "duplicate_rate": validation_metrics.get('duplicate_rate', 0),
            "job_match_rate": validation_metrics.get('job_match_rate', 0),
            "scraper_success_rate": validation_metrics.get('scraper_success_rate', 0),
            "effective_size_mb": effective_size.get('effective_size_mb', 0),
            "issues": issues,
            "is_valid": len(issues) == 0
        }
    except Exception as e:
        return {"error": str(e)}


def improve_based_on_s3_validation(cfg: dict, s3_validation: dict) -> tuple[dict, list[str]]:
    """Take corrective actions based on S3 validation results to improve miner score.
    
    This function analyzes S3 validation metrics and automatically adjusts the
    scraping configuration to address issues and boost ranking.
    
    Returns:
        tuple: (updated_config, list_of_changes_made)
    """
    changes = []
    
    if "error" in s3_validation:
        log(f"  Cannot improve: S3 validation error: {s3_validation['error']}")
        return cfg, changes
    
    total_entities = s3_validation.get("total_entities", 0)
    duplicate_rate = s3_validation.get("duplicate_rate", 0)
    job_match_rate = s3_validation.get("job_match_rate", 0)
    reddit_coverage = s3_validation.get("reddit_coverage", 0)
    x_coverage = s3_validation.get("x_coverage", 0)
    
    # Priority 1: Fix high duplicate rate by increasing cadence (less frequent scraping)
    if duplicate_rate > 5.0:
        current_cadence = next(
            (sc["cadence_seconds"] for sc in cfg["scraper_configs"] if sc["scraper_id"] == "Reddit.json"),
            60
        )
        if current_cadence < 120:
            new_cadence = min(current_cadence + 30, 120)
            cfg = set_reddit_cadence(cfg, new_cadence)
            changes.append(f"Reddit cadence: {current_cadence}s → {new_cadence}s (reduce duplicates: {duplicate_rate:.1f}%)")
    
    # Priority 2: Increase data volume if too low (need more entities for competitive scoring)
    # Target: at least 50,000 entities for competitive ranking
    if total_entities < 50000:
        for sc in cfg["scraper_configs"]:
            if "labels_to_scrape" in sc and len(sc["labels_to_scrape"]) > 0:
                current_max = sc["labels_to_scrape"][0].get("max_data_entities", 100)
                # Increase by 25% but cap at 200 to avoid overwhelming APIs
                new_max = min(int(current_max * 1.25), 200)
                if new_max > current_max:
                    sc["labels_to_scrape"][0]["max_data_entities"] = new_max
                    changes.append(f"{sc['scraper_id']}: max_data_entities {current_max} → {new_max} (boost volume)")
    
    # Priority 3: Improve job match rate by reducing max_age_hint_minutes
    # This ensures we collect fresher, more relevant data
    if job_match_rate < 95.0:
        for sc in cfg["scraper_configs"]:
            if "labels_to_scrape" in sc and len(sc["labels_to_scrape"]) > 0:
                current_age = sc["labels_to_scrape"][0].get("max_age_hint_minutes", 1440)
                # Reduce age hint to collect more recent data (better job matching)
                new_age = max(current_age - 240, 720)  # Reduce by 4 hours, min 12 hours
                if new_age < current_age:
                    sc["labels_to_scrape"][0]["max_age_hint_minutes"] = new_age
                    changes.append(f"{sc['scraper_id']}: max_age_hint_minutes {current_age} → {new_age} (improve job match)")
    
    # Priority 4: Add missing high-value sources if coverage is low
    if reddit_coverage < 1.0 or x_coverage < 1.0:
        cfg, label_changes = ensure_all_desirable_labels(cfg)
        changes.extend(label_changes)
    
    # Priority 5: If rank is critically low (bottom 20%), aggressively increase data collection
    if total_entities < 20000:
        for sc in cfg["scraper_configs"]:
            if "labels_to_scrape" in sc and len(sc["labels_to_scrape"]) > 0:
                current_max = sc["labels_to_scrape"][0].get("max_data_entities", 100)
                new_max = min(current_max + 50, 250)  # Aggressive increase
                if new_max > current_max:
                    sc["labels_to_scrape"][0]["max_data_entities"] = new_max
                    changes.append(f"{sc['scraper_id']}: max_data_entities {current_max} → {new_max} (critical rank boost)")
    
    return cfg, changes


def write_report(report: dict):
    ts = dt.datetime.now().strftime("%Y%m%d_%H%M")
    path = REPORT_DIR / f"report_{ts}.json"
    path.write_text(json.dumps(report, indent=2, default=str))

    # Keep only last 48 reports (24 hours at 30-min intervals)
    reports = sorted(REPORT_DIR.glob("report_*.json"))
    for old in reports[:-48]:
        old.unlink()


# ── Main ──────────────────────────────────────────────────────────────────────

def main():
    log("=" * 60)
    log("SN13 Monitor & Auto-Improve starting")

    # 1. Read metagraph score
    log("Fetching metagraph stats...")
    meta = get_metagraph_stats()
    log(f"  Metagraph: {meta}")

    # 2. Read database stats
    db = get_db_stats()
    log(f"  Database: {db}")

    # 3. Parse recent logs
    out_lines = read_tail(LOG_PATH, 1000)
    err_lines = read_tail(ERR_PATH, 500)
    feedback  = parse_log_feedback(out_lines + err_lines)
    log(f"  Log feedback: jobs_won={feedback['jobs_won']} failed={feedback['jobs_failed']} "
        f"nodata={feedback['jobs_nodata']} rate_limits={feedback['rate_limits']}")
    if feedback["top_labels"]:
        log(f"  Top Reddit labels: {feedback['top_labels'][:5]}")

    # 4. Load and improve config
    cfg = load_config()
    all_changes = []

    # 4a. Check Apify and toggle X scraper on/off automatically
    apify = check_apify_status()
    log(f"  Apify status: {apify}")
    x_in_cfg = x_scraper_in_config(cfg)
    if apify.get("exhausted") and x_in_cfg:
        cfg = remove_x_scraper(cfg)
        all_changes.append("Removed X.apidojo — Apify monthly limit exhausted (resets May 1)")
    elif apify.get("available") and not x_in_cfg:
        cfg = add_x_scraper(cfg)
        all_changes.append("Re-added X.apidojo — Apify credits available again")

    cfg, label_changes = ensure_all_desirable_labels(cfg)
    all_changes.extend(label_changes)

    cfg, cadence_changes = tune_cadences(cfg, feedback["rate_limits"], db)
    all_changes.extend(cadence_changes)

    if all_changes:
        save_config(cfg)
        log(f"  Config updated ({len(all_changes)} changes): {all_changes}")
        restart_miner()
    else:
        log("  Config unchanged — no improvements needed.")

    # 5. Run S3 validation test
    log("Running S3 validation test...")
    s3_validation = run_s3_validation()
    if "error" not in s3_validation:
        log(f"  S3 validation: entities={s3_validation.get('total_entities', 0)}, "
            f"coverage={s3_validation.get('reddit_coverage', 0)*100:.0f}%/{s3_validation.get('x_coverage', 0)*100:.0f}%, "
            f"valid={s3_validation.get('is_valid', False)}")
        if s3_validation.get("issues"):
            log(f"  S3 issues: {s3_validation.get('issues', [])}")
        
        # 5a. Take corrective actions based on S3 validation results
        log("  Applying S3-based improvements...")
        cfg, s3_changes = improve_based_on_s3_validation(cfg, s3_validation)
        if s3_changes:
            all_changes.extend(s3_changes)
            log(f"    S3 improvements applied: {s3_changes}")
            # Save config and restart miner to apply S3-based improvements
            save_config(cfg)
            log(f"  Config updated with S3 improvements ({len(s3_changes)} changes)")
            restart_miner()
        else:
            log("    No S3 improvements needed")
    else:
        log(f"  S3 validation error: {s3_validation.get('error')}")

    # 6. Alert conditions
    alerts = []
    if isinstance(meta, dict) and "incentive" in meta:
        if meta["incentive"] == 0.0:
            alerts.append("ALERT: Incentive is 0 — validator may be failing our data!")
        if meta["rank"] and meta["rank"] > meta["total_miners"] * 0.8:
            alerts.append(f"ALERT: Rank {meta['rank']}/{meta['total_miners']} — bottom 20%, need more data volume")
    if apify.get("exhausted"):
        alerts.append("ALERT: Apify free tier exhausted — X scraping disabled until May 1. Upgrade at apify.com ($49/mo Starter) to restore immediately.")
    if feedback["rate_limits"] > 50:
        alerts.append(f"ALERT: {feedback['rate_limits']} Reddit rate limits — cadence too aggressive")
    if feedback["recent_errors"]:
        alerts.append(f"ERRORS in logs: {feedback['recent_errors']}")
    
    # S3 validation alerts
    if isinstance(s3_validation, dict) and not s3_validation.get("is_valid", True):
        issues = s3_validation.get("issues", [])
        if issues:
            alerts.append(f"ALERT: S3 validation issues detected: {issues}")
        if s3_validation.get("duplicate_rate", 0) > 5.0:
            alerts.append(f"ALERT: High duplicate rate ({s3_validation.get('duplicate_rate', 0):.1f}%) — implement deduplication")
        if s3_validation.get("job_match_rate", 0) < 95.0:
            alerts.append(f"ALERT: Low job match rate ({s3_validation.get('job_match_rate', 0):.1f}%) — review data labels")

    for alert in alerts:
        log(f"  *** {alert}")

    # 7. Write report
    report = {
        "timestamp": dt.datetime.now().isoformat(),
        "metagraph": meta,
        "database": db,
        "feedback": feedback,
        "apify": apify,
        "config_changes": all_changes,
        "alerts": alerts,
        "s3_validation": s3_validation,
    }
    write_report(report)
    log(f"  Report saved to {REPORT_DIR}")
    log("=" * 60)


if __name__ == "__main__":
    main()
