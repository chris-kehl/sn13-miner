#!/usr/bin/env python3
"""
Verification script for BeautifulSoup Reddit Scraper Implementation

This script verifies that all components of the BS4 scraper are correctly installed.
"""

import ast
import json
import sys
from pathlib import Path

def check_file_syntax(filepath):
    """Check if a Python file has valid syntax."""
    try:
        with open(filepath, 'r') as f:
            source = f.read()
        ast.parse(source)
        return True, None
    except SyntaxError as e:
        return False, str(e)

def main():
    print("=" * 80)
    print("BeautifulSoup Reddit Scraper Implementation Verification")
    print("=" * 80)
    print()
    
    all_ok = True
    
    # 1. Check Python files for syntax errors
    print("1. Checking Python file syntax...")
    files_to_check = [
        "scraping/reddit/reddit_bs4_scraper.py",
        "scraping/scraper.py",
        "scraping/provider.py",
        "scripts/fetch_dynamic_desirability.py",
        "scripts/test_bs4_scraper.py",
    ]
    
    for filepath in files_to_check:
        ok, error = check_file_syntax(filepath)
        if ok:
            print(f"   [OK] {filepath}")
        else:
            print(f"   [FAIL] {filepath}: {error}")
            all_ok = False
    
    print()
    
    # 2. Check JSON configuration
    print("2. Checking JSON configuration...")
    try:
        with open("scraping/config/scraping_config.json", 'r') as f:
            config = json.load(f)
        scrapers = [sc["scraper_id"] for sc in config.get("scraper_configs", [])]
        if "Reddit.bs4" in scrapers:
            print(f"   [OK] Reddit.bs4 configured in scraping_config.json")
        else:
            print(f"   [FAIL] Reddit.bs4 not found in scraping_config.json")
            all_ok = False
    except Exception as e:
        print(f"   [FAIL] Error loading config: {e}")
        all_ok = False
    
    print()
    
    # 3. Check ScraperId enum
    print("3. Checking ScraperId enum...")
    try:
        with open("scraping/scraper.py", 'r') as f:
            content = f.read()
        if 'REDDIT_BS4 = "Reddit.bs4"' in content:
            print("   [OK] REDDIT_BS4 found in ScraperId enum")
        else:
            print("   [FAIL] REDDIT_BS4 not found in ScraperId enum")
            all_ok = False
    except Exception as e:
        print(f"   [FAIL] Error checking scraper.py: {e}")
        all_ok = False
    
    print()
    
    # 4. Check provider registration
    print("4. Checking provider registration...")
    try:
        with open("scraping/provider.py", 'r') as f:
            content = f.read()
        if "RedditBS4Scraper" in content and "ScraperId.REDDIT_BS4" in content:
            print("   [OK] RedditBS4Scraper registered in provider")
        else:
            print("   [FAIL] RedditBS4Scraper not properly registered")
            all_ok = False
    except Exception as e:
        print(f"   [FAIL] Error checking provider.py: {e}")
        all_ok = False
    
    print()
    
    # 5. Check requirements
    print("5. Checking requirements...")
    try:
        with open("requirements.txt", 'r') as f:
            content = f.read()
        if "beautifulsoup4" in content and "lxml" in content:
            print("   [OK] beautifulsoup4 and lxml in requirements.txt")
        else:
            print("   [FAIL] beautifulsoup4 or lxml missing from requirements.txt")
            all_ok = False
    except Exception as e:
        print(f"   [FAIL] Error checking requirements.txt: {e}")
        all_ok = False
    
    print()
    print("=" * 80)
    if all_ok:
        print("VERIFICATION PASSED: All components are correctly installed")
        print("=" * 80)
        print()
        print("Next steps:")
        print("1. Install dependencies: pip install -r requirements.txt")
        print("2. Update configuration: python scripts/fetch_dynamic_desirability.py")
        print("3. Test the scraper: python scripts/test_bs4_scraper.py")
        print("4. Run the miner: python ./neurons/miner.py ...")
        return 0
    else:
        print("VERIFICATION FAILED: Some components are missing or incorrect")
        print("=" * 80)
        return 1

if __name__ == "__main__":
    sys.exit(main())
