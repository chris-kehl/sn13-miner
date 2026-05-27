#!/usr/bin/env python3
"""
S3 Validation Test Script for Bittensor Subnet 13 Miner

This script evaluates a miner's performance against the S3 validation criteria
and provides actionable recommendations for ranking improvement.

Based on: https://github.com/chris-kehl/sn13-miner/blob/main/docs/s3_validation.md

Validation Criteria:
- Duplicate Rate: ≤5% (within same job)
- Scraper Success: ≥80%
- Job Match Rate: ≥95%
- Filename Format: data_YYYYMMDD_HHMMSS_{count}_{16hex}.parquet
- Record Count: Must match actual DataFrame length
- File Size: 15KB - 512MB per file
- Bytes per Row: ≥50 (to detect compression exploits)
"""

import os
import sys
import json
import sqlite3
import re
import random
import datetime as dt
import time
from pathlib import Path
from collections import defaultdict, Counter
import argparse
import subprocess
import hashlib

def load_scraping_config(config_path):
    """Load the scraping configuration to understand what data sources are being used."""
    try:
        with open(config_path, 'r') as f:
            return json.load(f)
    except Exception as e:
        print(f"Error loading scraping config: {e}")
        return None

def analyze_database(db_path):
    """Analyze the SQLite database to get statistics about stored data."""
    try:
        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()
        
        # Get basic statistics
        cursor.execute("SELECT source, COUNT(*), SUM(contentSizeBytes) FROM DataEntity GROUP BY source")
        rows = cursor.fetchall()
        
        source_map = {1: "Reddit", 2: "X/Twitter"}
        stats = {}
        for row in rows:
            source_name = source_map.get(row[0], f"Unknown({row[0]})")
            stats[source_name] = {
                "count": row[1],
                "bytes": row[2] or 0
            }
        
        # Get label distribution
        cursor.execute("SELECT source, label, COUNT(*) FROM DataEntity GROUP BY source, label")
        label_rows = cursor.fetchall()
        
        label_stats = defaultdict(lambda: defaultdict(int))
        for row in label_rows:
            source_name = source_map.get(row[0], f"Unknown({row[0]})")
            label_stats[source_name][row[1]] = row[2]
        
        conn.close()
        return stats, label_stats
    except Exception as e:
        print(f"Error analyzing database: {e}")
        return None, None

def validate_filename_format(filename):
    """Validate filename against the required S3 format."""
    # Pattern: data_YYYYMMDD_HHMMSS_{rowcount}_{16_char_hex}.parquet
    pattern = r"^data_\d{8}_\d{6}_\d+_[a-fA-F0-9]{16}\.parquet$"
    return bool(re.match(pattern, filename))

def check_scraping_config_coverage(config):
    """Check how well the scraping configuration covers high-value data sources."""
    if not config:
        return None
    
    # High-value Reddit subreddits (desirability 1.0)
    high_value_reddit = [
        "r/Bitcoin", "r/BitcoinCash", "r/Bittensor_", "r/Btc",
        "r/Cryptocurrency", "r/Cryptomarkets", "r/worldnews", "r/politics",
        "r/worldpolitics", "r/WallstreetBets", "r/EthereumClassic",
        "r/Ethtrader", "r/Filecoin", "r/Monero", "r/Polkadot", "r/Solana",
        "r/ethereum", "r/CryptoTechnology", "r/defi", "r/investing",
        "r/stocks", "r/Economics", "r/geopolitics", "r/technology",
        "r/artificial", "r/MachineLearning", "r/singularity",
        "r/Superstonk"
    ]
    
    # High-value X hashtags (desirability 1.0)
    high_value_x = [
        "#bitcoin", "#bitcoiner", "#bitcoinnews", "#btc", "#crypto",
        "#defi", "#decentralizedfinance", "#tao", "#Israel", "#Ukraine",
        "#Trump", "#Harris", "#macrocosmos", "#MacrocosmosAI",
        "#bittensor", "#cryptocurrency", "#ethereum", "#solana",
        "#web3", "#ai", "#artificialintelligence"
    ]
    
    reddit_configured = []
    reddit_missing = []
    x_configured = []
    x_missing = []
    
    for scraper_config in config.get("scraper_configs", []):
        if scraper_config.get("scraper_id") == "Reddit.json":
            labels = scraper_config.get("labels_to_scrape", [])[0].get("label_choices", [])
            for subreddit in high_value_reddit:
                if subreddit in labels:
                    reddit_configured.append(subreddit)
                else:
                    reddit_missing.append(subreddit)
        elif scraper_config.get("scraper_id") == "X.apidojo":
            labels = scraper_config.get("labels_to_scrape", [])[0].get("label_choices", [])
            for hashtag in high_value_x:
                if hashtag in labels:
                    x_configured.append(hashtag)
                else:
                    x_missing.append(hashtag)
    
    return {
        "reddit_configured": reddit_configured,
        "reddit_missing": reddit_missing,
        "x_configured": x_configured,
        "x_missing": x_missing,
        "reddit_coverage": len(reddit_configured) / len(high_value_reddit) if high_value_reddit else 0,
        "x_coverage": len(x_configured) / len(high_value_x) if high_value_x else 0
    }

def simulate_validation_metrics(db_stats, label_stats):
    """Simulate validation metrics based on database statistics."""
    # This is a simplified simulation - in reality, these would be based on actual file content validation
    
    # Simulate duplicate rate (based on label diversity)
    total_entities = sum([stats["count"] for stats in db_stats.values()])
    
    # Estimate duplicates based on label repetition
    duplicate_estimate = 0
    if label_stats:
        for source, labels in label_stats.items():
            total_source_entities = sum(labels.values())
            # Assume some percentage of duplicates based on label concentration
            # This is a very rough estimation
            unique_labels = len(labels)
            if unique_labels > 0:
                avg_per_label = total_source_entities / unique_labels
                # Estimate duplicates as entities beyond average per label
                duplicate_estimate += max(0, total_source_entities - (unique_labels * avg_per_label * 0.8))
    
    duplicate_rate = (duplicate_estimate / total_entities * 100) if total_entities > 0 else 0
    
    # Simulate job match rate (how well data matches high-value jobs)
    # This would normally be validated against actual job requirements
    job_match_rate = min(95, max(70, 100 - duplicate_rate))  # Simplified correlation
    
    # Simulate scraper success rate (how much data can be verified)
    # This would normally require actually re-scraping sampled content
    scraper_success_rate = min(95, max(75, 100 - (duplicate_rate * 0.5)))  # Simplified correlation
    
    return {
        "duplicate_rate": duplicate_rate,
        "job_match_rate": job_match_rate,
        "scraper_success_rate": scraper_success_rate,
        "total_entities": total_entities
    }

def calculate_effective_size(db_stats, job_coverage_rate):
    """Calculate effective size for competition scoring."""
    # Standard bytes per row estimation
    STANDARD_BYTES_PER_ROW = 300
    
    total_rows = 0
    for source, stats in db_stats.items():
        total_rows += stats["count"]
    
    row_based_size = total_rows * STANDARD_BYTES_PER_ROW
    coverage_ratio = job_coverage_rate / 100.0
    effective_size_bytes = row_based_size * (coverage_ratio ** 2)
    
    return {
        "total_rows": total_rows,
        "row_based_size_mb": row_based_size / (1024 * 1024),
        "effective_size_mb": effective_size_bytes / (1024 * 1024),
        "coverage_ratio": coverage_ratio
    }

def check_log_errors(log_path, lines=500):
    """Check miner logs for validation errors and warnings."""
    try:
        if not os.path.exists(log_path):
            return {"error": f"Log file not found: {log_path}"}
        
        result = subprocess.run(
            ["tail", "-n", str(lines), str(log_path)],
            capture_output=True, text=True
        )
        log_content = result.stdout
        
        # Look for common error patterns
        errors = []
        
        # Validation failures
        if "validation failed" in log_content.lower():
            errors.append("Validation failures detected in logs")
        
        # Duplicate warnings
        if "duplicate" in log_content.lower():
            errors.append("Duplicate data warnings detected")
        
        # Scraper errors
        if "scraper error" in log_content.lower() or "scraper failed" in log_content.lower():
            errors.append("Scraper errors detected")
        
        # S3 upload errors
        if "s3 upload failed" in log_content.lower() or "upload error" in log_content.lower():
            errors.append("S3 upload errors detected")
        
        # Rate limiting
        if "rate limit" in log_content.lower() or "429" in log_content:
            errors.append("Rate limiting detected - may affect data collection")
        
        return {
            "errors": errors,
            "log_sample": log_content[-2000:] if len(log_content) > 2000 else log_content
        }
    except Exception as e:
        return {"error": str(e)}


def check_metagraph_status(hotkey, netuid=13):
    """Check miner status in the metagraph."""
    try:
        import bittensor as bt
        
        sub = bt.subtensor(network="finney")
        meta = sub.metagraph(netuid=netuid)
        
        if hotkey not in meta.hotkeys:
            return {"error": f"Hotkey {hotkey} not found in metagraph"}
        
        uid = meta.hotkeys.index(hotkey)
        incentive = float(meta.I[uid])
        stake = float(meta.S[uid])
        emission = float(meta.E[uid])
        
        # Calculate rank
        sorted_incentives = sorted(meta.I.tolist(), reverse=True)
        rank = sorted_incentives.index(incentive) + 1
        total_miners = len(meta.hotkeys)
        
        return {
            "uid": uid,
            "incentive": incentive,
            "stake": stake,
            "emission": emission,
            "rank": rank,
            "total_miners": total_miners,
            "percentile": (total_miners - rank) / total_miners * 100
        }
    except Exception as e:
        return {"error": str(e)}


def generate_improvement_plan(issues, coverage, db_stats, validation_metrics):
    """Generate a prioritized improvement plan based on detected issues."""
    plan = []
    
    # Priority 1: Fix validation failures
    if validation_metrics.get("duplicate_rate", 0) > 5.0:
        plan.append({
            "priority": 1,
            "issue": "High duplicate rate detected",
            "action": "Implement deduplication in scraping pipeline",
            "details": "Add URI tracking to prevent storing duplicate content from the same source"
        })
    
    if validation_metrics.get("job_match_rate", 0) < 95.0:
        plan.append({
            "priority": 1,
            "issue": "Low job match rate",
            "action": "Review and align data labels with job requirements",
            "details": "Ensure scraped content matches the expected hashtags/subreddits for each job"
        })
    
    # Priority 2: Increase coverage
    if coverage:
        if coverage.get("reddit_coverage", 0) < 1.0:
            missing = len(coverage.get("reddit_missing", []))
            if missing > 0:
                plan.append({
                    "priority": 2,
                    "issue": f"Missing {missing} high-value Reddit sources",
                    "action": "Add missing subreddits to scraping config",
                    "details": f"Add to scraping_config.json: {coverage.get('reddit_missing', [])[:3]}"
                })
        
        if coverage.get("x_coverage", 0) < 1.0:
            missing = len(coverage.get("x_missing", []))
            if missing > 0:
                plan.append({
                    "priority": 2,
                    "issue": f"Missing {missing} high-value X sources",
                    "action": "Add missing hashtags to scraping config",
                    "details": f"Add to scraping_config.json: {coverage.get('x_missing', [])[:3]}"
                })
    
    # Priority 3: Increase data volume
    total_entities = sum([s.get("count", 0) for s in db_stats.values()]) if db_stats else 0
    if total_entities < 10000:
        plan.append({
            "priority": 3,
            "issue": "Low data volume",
            "action": "Increase scraping frequency or duration",
            "details": f"Current: {total_entities} entities. Target: >50,000 for competitive scoring"
        })
    
    # Priority 4: Optimize cadence
    plan.append({
        "priority": 4,
        "issue": "Scraping cadence optimization",
        "action": "Review and optimize scraping cadence settings",
        "details": "Reddit: 60s, X: 300s - ensure these match your API rate limits"
    })
    
    return sorted(plan, key=lambda x: x["priority"])


def run_validation_loop(args):
    """Run validation in a loop for continuous monitoring and improvement."""
    iteration = 0
    
    print("=" * 80)
    print("S3 Validation Loop Mode - Continuous Monitoring")
    print("=" * 80)
    print(f"Hotkey: {args.hotkey}")
    print(f"Check interval: {args.interval} seconds")
    print(f"Max iterations: {args.max_iterations if args.max_iterations > 0 else 'unlimited'}")
    print("=" * 80)
    print()
    
    while True:
        iteration += 1
        timestamp = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        
        print(f"\n[Iteration {iteration}] {timestamp}")
        print("-" * 80)
        
        # Run single validation
        run_single_validation(args, verbose=False)
        
        # Check if we should continue
        if args.max_iterations > 0 and iteration >= args.max_iterations:
            print(f"\nReached max iterations ({args.max_iterations}). Exiting loop.")
            break
        
        print(f"\nWaiting {args.interval} seconds until next check...")
        time.sleep(args.interval)


def run_single_validation(args, verbose=True):
    """Run a single validation check."""
    # Expand user path for database
    db_path = os.path.expanduser(args.db_path)
    
    if verbose:
        print("=" * 80)
        print("Bittensor Subnet 13 Miner S3 Validation Test")
        print("=" * 80)
        print(f"Hotkey: {args.hotkey}")
        print(f"Database: {db_path}")
        print(f"Config: {args.config_path}")
        print()
    
    # Load configuration
    if verbose:
        print("1. Loading scraping configuration...")
    config = load_scraping_config(args.config_path)
    if not config:
        print("   ERROR: Could not load scraping configuration")
        return False
    
    # Analyze database
    if verbose:
        print("2. Analyzing database statistics...")
    db_stats, label_stats = analyze_database(db_path)
    if db_stats is None:
        print("   ERROR: Could not analyze database")
        return False
    
    total_entities = sum([s.get("count", 0) for s in db_stats.values()])
    
    if verbose:
        print(f"   Database contains {total_entities:,} entities")
        for source, stats in db_stats.items():
            print(f"   - {source}: {stats.get('count', 0):,} entities ({stats.get('bytes', 0) / (1024*1024):.1f} MB)")
        print()
    
    # Check scraping configuration coverage
    if verbose:
        print("3. Evaluating scraping configuration coverage...")
    coverage = check_scraping_config_coverage(config)
    if coverage:
        if verbose:
            print(f"   Reddit coverage: {coverage.get('reddit_coverage', 0)*100:.1f}% ({len(coverage.get('reddit_configured', []))}/{len(coverage.get('reddit_configured', [])) + len(coverage.get('reddit_missing', []))})")
            print(f"   X coverage: {coverage.get('x_coverage', 0)*100:.1f}% ({len(coverage.get('x_configured', []))}/{len(coverage.get('x_configured', [])) + len(coverage.get('x_missing', []))})")
            
            if coverage.get('reddit_missing'):
                print(f"   Missing high-value Reddit sources: {len(coverage.get('reddit_missing', []))} total")
            if coverage.get('x_missing'):
                print(f"   Missing high-value X sources: {len(coverage.get('x_missing', []))} total")
        print()
    
    # Simulate validation metrics
    if verbose:
        print("4. Simulating validation metrics...")
    validation_metrics = simulate_validation_metrics(db_stats, label_stats)
    
    if verbose:
        print(f"   Estimated duplicate rate: {validation_metrics.get('duplicate_rate', 0):.1f}% (max allowed: 5.0%)")
        print(f"   Estimated job match rate: {validation_metrics.get('job_match_rate', 0):.1f}% (min required: 95.0%)")
        print(f"   Estimated scraper success rate: {validation_metrics.get('scraper_success_rate', 0):.1f}% (min required: 80.0%)")
        print()
    
    # Calculate effective size
    if verbose:
        print("5. Calculating effective size for competition scoring...")
    avg_job_coverage = (coverage.get('reddit_coverage', 0) + coverage.get('x_coverage', 0)) / 2 if coverage else 0
    effective_size = calculate_effective_size(db_stats, avg_job_coverage * 100)
    
    if verbose:
        print(f"   Total estimated rows: {effective_size.get('total_rows', 0):,}")
        print(f"   Row-based size: {effective_size.get('row_based_size_mb', 0):.1f} MB")
        print(f"   Effective size: {effective_size.get('effective_size_mb', 0):.1f} MB (with {avg_job_coverage*100:.1f}% coverage)")
        print()
    
    # Check metagraph status
    if verbose:
        print("6. Checking metagraph status...")
    metagraph_status = check_metagraph_status(args.hotkey)
    if "error" not in metagraph_status:
        if verbose:
            print(f"   UID: {metagraph_status.get('uid')}")
            print(f"   Rank: {metagraph_status.get('rank')}/{metagraph_status.get('total_miners')} (top {metagraph_status.get('percentile', 0):.1f}%)")
            print(f"   Incentive: {metagraph_status.get('incentive', 0):.6f}")
            print(f"   Emission: {metagraph_status.get('emission', 0):.6f} τ")
    else:
        if verbose:
            print(f"   Warning: {metagraph_status.get('error')}")
    
    if verbose:
        print()
    
    # Determine validation status
    if verbose:
        print("7. Validation Status Assessment:")
    issues = []
    
    if validation_metrics.get("duplicate_rate", 0) > 5.0:
        issues.append(f"High duplicate rate: {validation_metrics.get('duplicate_rate', 0):.1f}% (max allowed: 5.0%)")
    
    if validation_metrics.get("job_match_rate", 0) < 95.0:
        issues.append(f"Low job match rate: {validation_metrics.get('job_match_rate', 0):.1f}% (min required: 95.0%)")
    
    if validation_metrics.get("scraper_success_rate", 0) < 80.0:
        issues.append(f"Low scraper success rate: {validation_metrics.get('scraper_success_rate', 0):.1f}% (min required: 80.0%)")
    
    if avg_job_coverage < 0.8:
        issues.append(f"Low job coverage: {avg_job_coverage*100:.1f}% (recommended: >80%)")
    
    if verbose:
        if not issues:
            print("   ✓ PASS: No critical issues detected")
            print("   Your miner should pass S3 validation and receive rewards")
        else:
            print("   ✗ WARNING: Issues detected that may cause validation failure:")
            for issue in issues:
                print(f"     - {issue}")
        print()
    
    # Generate and display improvement plan
    if verbose or issues:
        if verbose:
            print("8. Improvement Plan:")
        plan = generate_improvement_plan(issues, coverage, db_stats, validation_metrics)
        
        if plan:
            if verbose:
                for item in plan[:5]:  # Show top 5
                    print(f"   Priority {item.get('priority')}: {item.get('issue')}")
                    print(f"     Action: {item.get('action')}")
                    print(f"     Details: {item.get('details')}")
                    print()
        else:
            if verbose:
                print("   No critical improvements needed - miner is well configured")
    
    if verbose:
        print("=" * 80)
        print("Test completed. Review the results above for actionable insights.")
        print("=" * 80)
    
    return len(issues) == 0


def main():
    parser = argparse.ArgumentParser(
        description="Test Bittensor Subnet 13 Miner against S3 Validation Criteria",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Single validation check
  python3 scripts/s3_validation_test.py --hotkey 5CFK5sbPBzge4m286TcXe5hm6jb23az2dwWAUtVxwPQHtrG5

  # Continuous monitoring loop
  python3 scripts/s3_validation_test.py --hotkey YOUR_HOTKEY --loop --interval 300

  # Custom database path
  python3 scripts/s3_validation_test.py --hotkey YOUR_HOTKEY --db-path /path/to/SqliteMinerStorage.sqlite
        """
    )
    parser.add_argument("--db-path", default="~/SqliteMinerStorage.sqlite", 
                        help="Path to SQLite database (default: ~/SqliteMinerStorage.sqlite)")
    parser.add_argument("--config-path", default="./scraping/config/scraping_config.json",
                        help="Path to scraping config (default: ./scraping/config/scraping_config.json)")
    parser.add_argument("--hotkey", required=True, help="Miner hotkey for validation")
    parser.add_argument("--loop", action="store_true", 
                        help="Run in continuous monitoring loop mode")
    parser.add_argument("--interval", type=int, default=300,
                        help="Seconds between checks in loop mode (default: 300)")
    parser.add_argument("--max-iterations", type=int, default=0,
                        help="Max iterations in loop mode (0 = unlimited, default: 0)")
    
    args = parser.parse_args()
    
    if args.loop:
        run_validation_loop(args)
    else:
        run_single_validation(args, verbose=True)


if __name__ == "__main__":
    main()
