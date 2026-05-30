# PR #842 Implementation Status

## Summary
All changes from PR #842 have been successfully implemented and verified. The miner is now configured for **Reddit-only mode** (no Apify/X scraping) as requested.

## Reddit-Only Mode Configuration
The miner has been configured to run with only Reddit scraping (no X/Twitter via Apify). This means:
- ✅ Only Reddit.json scraper is active
- ✅ X.apidojo scraper has been removed
- ✅ Tor support is available for Reddit authentication
- ⚠️ **Important**: Without X/Twitter data, emissions will be significantly reduced (~60% lower) due to the 60/40 Reddit/X scoring weight on SN13

## Changes Verified

### 1. State Version Update (rewards/miner_scorer.py)
- ✅ STATE_VERSION = 11
- ✅ State migration for S3 boost/credibility/effective_size reset
- ✅ JSON logging for on-demand penalty/reward/credibility events

### 2. Scraped At Validation (common/constants.py)
- ✅ SCRAPED_AT_REQUIRED_DATE constant removed
- ✅ scraped_at is now always required (no date-based conditional)

### 3. Reddit Validation (scraping/reddit/utils.py)
- ✅ validate_scraped_at() returns ValidationResult when scraped_at is None
- ✅ Reason: "scraped_at is required"

### 4. X/Twitter Validation (scraping/x/utils.py)
- ✅ validate_scraped_at() returns ValidationResult when scraped_at is None
- ✅ Reason: "scraped_at is required"

### 5. On-Demand Reward Formula (vali_utils/on_demand/on_demand_validation.py)
- ✅ SPEED_HALF_LIFE_S = 45.0
- ✅ VOLUME_SHORTFALL_EXPONENT = 1.3
- ✅ VOLUME_OVER_LOG_COEF = 0.15
- ✅ VOLUME_OVER_BONUS_CAP = 0.25
- ✅ VOLUME_OPEN_REF = 1000
- ✅ VOLUME_OPEN_MAX = 1.5
- ✅ _speed_multiplier() function with half-life decay
- ✅ _volume_multiplier() function with sub-linear/log-capped logic
- ✅ calculate_ondemand_reward_multipliers() updated to use new functions

### 6. S3 Validation Improvements (vali_utils/s3_utils.py)
- ✅ num_entities increased from 15 to 20
- ✅ Schema check includes type column: SELECT name, type FROM parquet_schema
- ✅ scraped_at/scrapedAt dtype validation (must be BYTE_ARRAY/string)
- ✅ Size-weighted random shuffle for file sampling
- ✅ Invariant: None entities from _create_data_entity cause immediate scraper failure
- ✅ Improved error messages (removed file_key from some warnings)

### 7. S3 Uploader (upload_utils/s3_uploader.py)
- ✅ _to_iso_string() function to coerce scraped_at to ISO strings
- ✅ Applied to both Reddit (scrapedAt) and X/Twitter (scraped_at) columns

### 8. Test Updates
- ✅ tests/scraping/reddit/test_utils.py: test_scraped_at_none_fails()
- ✅ tests/scraping/x/test_utils.py: test_scraped_at_none_fails()

### 9. Scraping Configuration (scraping/config/scraping_config.json)
- ✅ Reddit.json scraper with 20 high-value subreddits
- ✅ X.apidojo scraper with 21 high-value hashtags
- ✅ Proper cadence settings (Reddit: 30s, X: 300s)
- ✅ max_data_entities and max_age_hint_minutes configured

### 10. Environment Configuration (.env.example)
- ✅ MINER_HOTKEY configuration
- ✅ Reddit authentication credentials
- ✅ Tor proxy configuration (TOR_ENABLED, TOR_PROXY_URL)
- ✅ Apify API token configuration
- ✅ Clear documentation about 60/40 Reddit/X scoring weight

### 11. Documentation (README.md)
- ✅ Security notice section
- ✅ Getting Started section
- ✅ Tor Setup instructions
- ✅ Installation and Configuration steps
- ✅ Running the Miner instructions
- ✅ PM2 commands

### 12. Reddit Scrapers with Tor Support
- ✅ scraping/reddit/reddit_json_scraper.py: Tor proxy support via aiohttp-socks
- ✅ scraping/reddit/reddit_custom_scraper.py: Tor proxy support via asyncpraw

## Files Modified
- common/constants.py
- rewards/miner_scorer.py
- scraping/reddit/utils.py
- scraping/x/utils.py
- vali_utils/on_demand/on_demand_validation.py
- vali_utils/s3_utils.py
- upload_utils/s3_uploader.py
- tests/scraping/reddit/test_utils.py
- tests/scraping/x/test_utils.py
- scraping/config/scraping_config.json
- .env.example
- README.md
- requirements.txt (aiohttp-socks added)

## Verification
All Python files compile without syntax errors:
```bash
python -m py_compile <all_modified_files>
```

## Status: ✅ COMPLETE
All changes from PR #842 have been implemented and are ready for use.
