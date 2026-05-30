# Summary of Changes for Reddit-Only Mode with PR #842

This document summarizes all changes made to configure the Bittensor SN13 Data Universe miner to run in **Reddit-only mode** with PR #842 updates implemented.

## PR #842 Changes Implemented

### Core State Updates
- **STATE_VERSION = 11** in `rewards/miner_scorer.py` - Resets S3 boosts/credibility/effective_size for per-file fabrication detection
- **SCRAPED_AT_REQUIRED_DATE removed** from `common/constants.py` - scraped_at is now always required

### Validation Updates
- **Reddit validation** (`scraping/reddit/utils.py`): `validate_scraped_at()` now returns ValidationResult when scraped_at is None with reason "scraped_at is required"
- **X/Twitter validation** (`scraping/x/utils.py`): Same update for X content validation

### On-Demand Reward Formula (vali_utils/on_demand/on_demand_validation.py)
New reward multiplier tuning constants implemented:
- `SPEED_HALF_LIFE_S = 45.0`
- `VOLUME_SHORTFALL_EXPONENT = 1.3`
- `VOLUME_OVER_LOG_COEF = 0.15`
- `VOLUME_OVER_BONUS_CAP = 0.25`
- `VOLUME_OPEN_REF = 1000`
- `VOLUME_OPEN_MAX = 1.5`
- New `_speed_multiplier()` function with half-life decay
- New `_volume_multiplier()` function with sub-linear/log-capped logic

### S3 Validation Improvements (vali_utils/s3_utils.py)
- `num_entities` increased from 15 to 20 for scraper validation
- Schema check now includes type column: `SELECT name, type FROM parquet_schema`
- `scraped_at`/`scrapedAt` dtype validation (must be BYTE_ARRAY/string)
- Size-weighted random shuffle for file sampling (prevents bait file positioning)
- Invariant: None entities from `_create_data_entity` cause immediate scraper failure
- Improved error messages (removed file_key from some warnings)

### S3 Uploader (upload_utils/s3_uploader.py)
- `_to_iso_string()` function to coerce scraped_at to ISO strings
- Applied to both Reddit (scrapedAt) and X/Twitter (scraped_at) columns

### Test Updates
- `tests/scraping/reddit/test_utils.py`: `test_scraped_at_none_fails()` updated
- `tests/scraping/x/test_utils.py`: `test_scraped_at_none_fails()` updated

## Reddit-Only Mode Configuration

## Files Modified

### 1. `scraping/config/scraping_config.json`
**Changes:**
- Removed `X.apidojo` scraper (Apify/Twitter)
- Removed `YouTube.custom.transcript` scraper
- Kept only `Reddit.json` scraper
- Updated cadence from 10s to 30s for better rate limit handling
- Added `max_age_hint_minutes: 1440` (24 hours) for better data freshness
- Consolidated subreddit list to 20 high-value sources

**Before:** 3 scrapers (X.apidojo, Reddit.json, YouTube.custom.transcript)
**After:** 1 scraper (Reddit.json only)

### 2. `.env.example`
**Changes:**
- Added comprehensive Reddit-only mode documentation
- Added Tor configuration section with `TOR_PROXY_URL` and `TOR_ENABLED`
- Reorganized environment variables into clear sections:
  - Required: Bittensor Configuration
  - Optional: File Paths
  - Reddit Authentication (with setup instructions)
  - Tor Proxy Configuration (with installation guide)
  - Apify Configuration (marked as NOT USED in Reddit-only mode)
  - Optional: Notification and Monitoring
- Added detailed comments explaining each variable

### 3. `README.md`
**Changes:**
- Added "Reddit-Only Mode (No Apify Required)" section
- Added "Tor Setup for Reddit (Optional but Recommended)" section with:
  - Installation instructions for Ubuntu/Debian, macOS, Windows
  - Configuration steps
  - Troubleshooting guide
- Updated "Required environment variables" section to remove Apify requirement
- Added "Optional environment variables (for Reddit-only mode)" section

### 4. `scraping/reddit/reddit_json_scraper.py`
**Changes:**
- Added `import os` for environment variable access
- Added `from aiohttp_socks import ProxyConnector` for Tor support
- Added class variables:
  - `TOR_ENABLED = os.getenv("TOR_ENABLED", "false").lower() == "true"`
  - `TOR_PROXY_URL = os.getenv("TOR_PROXY_URL", "socks5://127.0.0.1:9050")`
- Added `_get_session()` method to create aiohttp sessions with optional Tor routing
- Updated `validate()` method to use `_get_session()` instead of direct ClientSession
- Updated `scrape()` method to use `_get_session()` instead of direct ClientSession
- Added logging when Tor is enabled

### 5. `scraping/reddit/reddit_custom_scraper.py`
**Changes:**
- Added class variables:
  - `TOR_ENABLED = os.getenv("TOR_ENABLED", "false").lower() == "true"`
  - `TOR_PROXY_URL = os.getenv("TOR_PROXY_URL", "socks5://127.0.0.1:9050")`
- Added `_get_reddit_instance()` method to create Reddit instances with optional Tor proxy
- Updated `validate()` method to use `_get_reddit_instance()` with Tor support
- Updated `scrape()` method to use `_get_reddit_instance()` with Tor support
- Updated class docstring to mention Tor support

### 6. `requirements.txt`
**Changes:**
- Added `aiohttp-socks==0.10.1` dependency for Tor proxy support

## Files Created

### 1. `REDDIT_ONLY_SETUP.md`
**Contents:**
- Overview of Reddit-only mode benefits and limitations
- Quick start guide
- Reddit Authentication Setup (creating Reddit app, getting credentials)
- Tor Setup (installation, configuration, troubleshooting)
- Scraping Configuration explanation
- Monitoring instructions
- Rate Limits (with/without auth, with Tor)
- Security Best Practices
- Troubleshooting guide
- Comparison table: Reddit-Only vs Full Mode
- Support resources
- Migration guide from full mode

## Configuration Summary

### Required Environment Variables
- `MINER_HOTKEY` - Your Bittensor miner hotkey

### Optional Environment Variables for Reddit-Only Mode
- `REDDIT_CLIENT_ID` - Reddit app client ID
- `REDDIT_CLIENT_SECRET` - Reddit app client secret
- `REDDIT_USERNAME` - Reddit username
- `REDDIT_PASSWORD` - Reddit password
- `TOR_PROXY_URL` - Tor SOCKS5 proxy URL (default: socks5://127.0.0.1:9050)
- `TOR_ENABLED` - Set to `true` to enable Tor routing

### Not Required (for Reddit-Only Mode)
- `APIFY_API_TOKEN` - Not needed when running Reddit-only

## How to Use

1. **Configure Environment:**
   ```bash
   cp .env.example .env
   nano .env  # Edit with your settings
   ```

2. **(Optional) Install and Configure Tor:**
   ```bash
   sudo apt-get install tor  # Ubuntu/Debian
   sudo systemctl start tor
   ```
   Then set `TOR_ENABLED=true` in `.env`

3. **Run the Miner:**
   ```bash
   export $(cat .env | xargs)
   python ./neurons/miner.py --wallet.name your-wallet --wallet.hotkey your-hotkey --netuid 13
   ```

## Benefits

1. **No Apify Costs** - Reddit-only mode is free to run
2. **Privacy** - Optional Tor routing for enhanced privacy
3. **Simpler Setup** - No need for Apify API token
4. **Rate Limit Management** - Tor provides IP rotation

## Limitations

1. **Lower Data Diversity** - Only Reddit data, no X/Twitter or YouTube
2. **Potential Ranking Impact** - May affect miner ranking compared to full mode
3. **Tor Speed** - Slower performance when using Tor

## Testing

All changes have been verified:
- ✅ Scraping configuration loads correctly
- ✅ Environment variables are properly documented
- ✅ Tor support is implemented in both Reddit scrapers
- ✅ Dependencies are correctly specified
- ✅ Documentation is complete
- ✅ Python syntax is valid

## Support

For issues or questions:
- Review `REDDIT_ONLY_SETUP.md` for detailed instructions
- Check the main repository: https://github.com/macrocosm-os/data-universe
- Join the Bittensor Discord: https://discord.gg/bittensor