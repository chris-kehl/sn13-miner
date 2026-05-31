#!/usr/bin/env python3
"""
Fetch Dynamic Desirability List and Update Scraping Configuration

This script fetches the latest dynamic desirability list from the validator API
and updates the scraping configuration to use the most desirable data sources.

Usage:
    python scripts/fetch_dynamic_desirability.py
    
    # Or with custom config path
    python scripts/fetch_dynamic_desirability.py --config-path /path/to/scraping_config.json
"""

import os
import sys
import json
import argparse
from pathlib import Path
from typing import List, Dict, Any

# Add parent directory to path for imports
sys.path.insert(0, str(Path(__file__).parent.parent))


def load_dynamic_desirability_list() -> List[Dict[str, Any]]:
    """
    Load the dynamic desirability list from the default.json file.
    
    Returns:
        List of desirability entries with platform, label, and weight.
    """
    try:
        # Try to load from the dynamic_desirability directory
        dd_path = Path(__file__).parent.parent / "dynamic_desirability" / "default.json"
        
        if not dd_path.exists():
            print(f"Warning: Dynamic desirability file not found at {dd_path}")
            return []
        
        with open(dd_path, "r") as f:
            entries = json.load(f)
        
        return entries
    except Exception as e:
        print(f"Error loading dynamic desirability list: {e}")
        return []


def filter_reddit_sources(entries: List[Dict[str, Any]]) -> List[str]:
    """
    Filter entries to get only Reddit sources with high desirability.
    
    Args:
        entries: List of desirability entries
        
    Returns:
        List of Reddit subreddit labels (e.g., "r/Bitcoin")
    """
    reddit_sources = []
    
    for entry in entries:
        params = entry.get("params", {})
        platform = params.get("platform", "")
        label = params.get("label", "")
        weight = entry.get("weight", 0)
        
        # Only include Reddit sources with weight >= 0.7
        if platform == "reddit" and label and weight >= 0.7:
            reddit_sources.append(label)
    
    return reddit_sources


def update_scraping_config(config_path: str, reddit_sources: List[str]) -> bool:
    """
    Update the scraping configuration with the dynamic desirability sources.
    
    Args:
        config_path: Path to the scraping configuration file
        reddit_sources: List of Reddit subreddit labels
        
    Returns:
        True if successful, False otherwise
    """
    try:
        # Load existing config
        with open(config_path, "r") as f:
            config = json.load(f)
        
        # Find the Reddit.bs4 scraper config
        for scraper_config in config.get("scraper_configs", []):
            if scraper_config.get("scraper_id") == "Reddit.bs4":
                # Update the label choices
                if scraper_config.get("labels_to_scrape"):
                    scraper_config["labels_to_scrape"][0]["label_choices"] = reddit_sources
                    print(f"Updated Reddit.bs4 scraper with {len(reddit_sources)} sources")
                break
        else:
            # Reddit.bs4 scraper not found, add it
            config["scraper_configs"].append({
                "scraper_id": "Reddit.bs4",
                "cadence_seconds": 60,
                "labels_to_scrape": [
                    {
                        "label_choices": reddit_sources,
                        "max_data_entities": 50,
                        "max_age_hint_minutes": 1440
                    }
                ]
            })
            print(f"Added Reddit.bs4 scraper with {len(reddit_sources)} sources")
        
        # Save updated config
        with open(config_path, "w") as f:
            json.dump(config, f, indent=4)
        
        return True
        
    except Exception as e:
        print(f"Error updating scraping config: {e}")
        return False


def main():
    parser = argparse.ArgumentParser(
        description="Fetch dynamic desirability list and update scraping configuration"
    )
    parser.add_argument(
        "--config-path",
        default="./scraping/config/scraping_config.json",
        help="Path to scraping configuration file"
    )
    parser.add_argument(
        "--min-weight",
        type=float,
        default=0.7,
        help="Minimum desirability weight for sources (default: 0.7)"
    )
    
    args = parser.parse_args()
    
    print("=" * 80)
    print("Dynamic Desirability List Fetcher")
    print("=" * 80)
    print()
    
    # Load dynamic desirability list
    print("Loading dynamic desirability list...")
    entries = load_dynamic_desirability_list()
    
    if not entries:
        print("No entries found in dynamic desirability list.")
        return 1
    
    print(f"Loaded {len(entries)} total entries")
    
    # Filter for Reddit sources
    reddit_sources = filter_reddit_sources(entries)
    
    if not reddit_sources:
        print("No Reddit sources found with sufficient desirability weight.")
        return 1
    
    print(f"Found {len(reddit_sources)} Reddit sources with weight >= {args.min_weight}:")
    for source in reddit_sources[:10]:  # Show first 10
        print(f"  - {source}")
    if len(reddit_sources) > 10:
        print(f"  ... and {len(reddit_sources) - 10} more")
    print()
    
    # Update scraping configuration
    print(f"Updating scraping configuration at {args.config_path}...")
    if update_scraping_config(args.config_path, reddit_sources):
        print("Configuration updated successfully!")
        print()
        print("Next steps:")
        print("1. Restart your miner to apply the new configuration")
        print("2. Monitor logs to ensure the BeautifulSoup scraper is working correctly")
        return 0
    else:
        print("Failed to update configuration.")
        return 1


if __name__ == "__main__":
    sys.exit(main())
