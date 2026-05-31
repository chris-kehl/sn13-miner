#!/usr/bin/env python3
"""
Test script for the BeautifulSoup Reddit Scraper

This script tests the RedditBS4Scraper to ensure it can successfully
scrape data from Reddit without 403 errors.

Usage:
    python scripts/test_bs4_scraper.py
    
    # Test specific subreddit
    python scripts/test_bs4_scraper.py --subreddit r/Bitcoin
    
    # Test with Tor
    TOR_ENABLED=true python scripts/test_bs4_scraper.py
"""

import os
import sys
import asyncio
import argparse
from pathlib import Path

# Add parent directory to path for imports
sys.path.insert(0, str(Path(__file__).parent.parent))

from scraping.reddit.reddit_bs4_scraper import RedditBS4Scraper
from scraping.scraper import ScrapeConfig
from common.data import DataLabel
from common.date_range import DateRange
import datetime as dt


async def test_scraper(subreddit: str = "r/Bitcoin", limit: int = 5):
    """Test the BeautifulSoup scraper with a specific subreddit."""
    
    print("=" * 80)
    print("BeautifulSoup Reddit Scraper Test")
    print("=" * 80)
    print(f"Testing subreddit: {subreddit}")
    print(f"Entity limit: {limit}")
    print(f"Tor enabled: {os.getenv('TOR_ENABLED', 'false')}")
    print()
    
    # Initialize scraper
    print("Initializing scraper...")
    scraper = RedditBS4Scraper()
    
    # Create scrape config
    config = ScrapeConfig(
        entity_limit=limit,
        date_range=DateRange(
            start=dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=24),
            end=dt.datetime.now(dt.timezone.utc)
        ),
        labels=[DataLabel(value=subreddit)]
    )
    
    # Perform scrape
    print(f"Scraping {subreddit}...")
    try:
        entities = await scraper.scrape(config)
        
        print()
        print(f"✓ Successfully scraped {len(entities)} entities")
        print()
        
        if entities:
            print("Sample entities:")
            for i, entity in enumerate(entities[:3], 1):
                print(f"  {i}. {entity.uri}")
                print(f"     Size: {entity.content_size_bytes} bytes")
                print(f"     Created: {entity.datetime}")
                print()
            
            return True
        else:
            print("⚠ No entities were scraped. This may indicate:")
            print("  - The subreddit is empty or private")
            print("  - Reddit is blocking requests (try enabling Tor)")
            print("  - The HTML structure has changed")
            return False
            
    except Exception as e:
        print(f"✗ Error during scraping: {e}")
        import traceback
        traceback.print_exc()
        return False


def main():
    parser = argparse.ArgumentParser(
        description="Test the BeautifulSoup Reddit Scraper"
    )
    parser.add_argument(
        "--subreddit",
        default="r/Bitcoin",
        help="Subreddit to test (default: r/Bitcoin)"
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=5,
        help="Number of entities to scrape (default: 5)"
    )
    
    args = parser.parse_args()
    
    # Run test
    success = asyncio.run(test_scraper(args.subreddit, args.limit))
    
    print("=" * 80)
    if success:
        print("✓ Test PASSED")
        return 0
    else:
        print("✗ Test FAILED")
        return 1


if __name__ == "__main__":
    sys.exit(main())
