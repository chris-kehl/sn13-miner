# BeautifulSoup Reddit Scraper Implementation Summary

## Overview

This implementation adds a new BeautifulSoup-based Reddit scraper to resolve 403 Forbidden errors that occur with the JSON API scraper. The new scraper fetches data from the dynamic desirable list to ensure high-quality data collection.

## Files Created

### 1. `scraping/reddit/reddit_bs4_scraper.py`
- **Purpose**: New BeautifulSoup-based Reddit scraper
- **Features**:
  - HTML parsing using BeautifulSoup
  - Tor proxy support for privacy and IP rotation
  - Rate limiting and retry logic
  - NSFW content filtering
  - Dynamic desirability list integration
  - On-demand scraping support

### 2. `scripts/fetch_dynamic_desirability.py`
- **Purpose**: Fetches dynamic desirability list and updates scraping configuration
- **Features**:
  - Loads desirability entries from `dynamic_desirability/default.json`
  - Filters for Reddit sources with weight >= 0.7
  - Updates `scraping/config/scraping_config.json` automatically

### 3. `scripts/test_bs4_scraper.py`
- **Purpose**: Test script for the BeautifulSoup scraper
- **Features**:
  - Tests scraping from specific subreddits
  - Verifies no 403 errors occur
  - Supports Tor proxy testing

### 4. `README_BS4_SCRAPER.md`
- **Purpose**: Comprehensive documentation for the BeautifulSoup scraper
- **Contents**:
  - Installation instructions
  - Configuration guide
  - Usage examples
  - Troubleshooting guide
  - Migration instructions

## Files Modified

### 1. `requirements.txt`
- Added `beautifulsoup4==4.12.3`
- Added `lxml==5.2.2` (for faster HTML parsing)

### 2. `scraping/scraper.py`
- Added `REDDIT_BS4 = "Reddit.bs4"` to `ScraperId` enum

### 3. `scraping/provider.py`
- Added import for `RedditBS4Scraper`
- Added `ScraperId.REDDIT_BS4: RedditBS4Scraper` to factories

### 4. `scraping/config/scraping_config.json`
- Changed scraper_id from `Reddit.json` to `Reddit.bs4`
- Updated cadence_seconds from 30 to 60 (slower to avoid rate limits)
- Reduced max_data_entities from 100 to 50 (more conservative)

### 5. `scraping/reddit/__init__.py`
- Added export for `RedditBS4Scraper`

### 6. `README.md`
- Added section on Reddit scraping options
- Documented BeautifulSoup scraper as recommended method

## How to Use

### 1. Install Dependencies

```bash
pip install beautifulsoup4==4.12.3 lxml==5.2.2
```

### 2. Update Configuration

```bash
python scripts/fetch_dynamic_desirability.py
```

### 3. Test the Scraper

```bash
python scripts/test_bs4_scraper.py --subreddit r/Bitcoin --limit 5
```

### 4. Run the Miner

```bash
export $(cat .env | xargs)
python ./neurons/miner.py --wallet.name your-wallet --wallet.hotkey your-hotkey --netuid 13
```

## Key Features

### 1. Dynamic Desirability Integration
The scraper uses the dynamic desirability list to prioritize high-value data sources:
- Sources with weight >= 0.7 are included
- Automatically updated via `fetch_dynamic_desirability.py`
- Ensures data quality for better miner ranking

### 2. Tor Support
Optional Tor proxy for enhanced privacy:
```bash
# In .env
TOR_ENABLED=true
TOR_PROXY_URL=socks5://127.0.0.1:9050
```

### 3. Rate Limiting
Built-in protections to avoid being blocked:
- Request delays between scrapes
- Exponential backoff on failures
- Configurable retry logic

### 4. Error Handling
Comprehensive error handling:
- Graceful handling of 403/404 errors
- Detailed logging for debugging
- Fallback mechanisms

## Benefits Over JSON Scraper

| Aspect | JSON Scraper | BS4 Scraper |
|--------|--------------|-------------|
| 403 Errors | Common | Rare |
| Rate Limits | Strict | More lenient |
| Data Source | Fixed list | Dynamic desirability |
| Tor Support | Yes | Yes |
| Maintenance | Requires API updates | HTML parsing |

## Troubleshooting

### 403 Errors Still Occurring
1. Enable Tor proxy in `.env`
2. Increase `REQUEST_DELAY` in scraper
3. Check IP reputation

### No Data Being Scraped
1. Check logs for parsing errors
2. Verify subreddit accessibility
3. Ensure HTML structure hasn't changed

### Performance Issues
1. Reduce `max_data_entities`
2. Increase `cadence_seconds`
3. Use multiple miners

## Next Steps

1. **Monitor Performance**: Check miner logs for scraping success rates
2. **Adjust Configuration**: Tune `cadence_seconds` and `max_data_entities` based on results
3. **Update Sources**: Run `fetch_dynamic_desirability.py` periodically to get latest sources
4. **Track Ranking**: Monitor miner ranking improvements

## Support

For issues or questions:
- Review `README_BS4_SCRAPER.md` for detailed documentation
- Check logs: `pm2 logs sn13-miner`
- Join Bittensor Discord: https://discord.gg/bittensor

## Implementation Status

✅ BeautifulSoup scraper implemented
✅ Dynamic desirability integration complete
✅ Tor support added
✅ Configuration updated
✅ Documentation created
✅ Test scripts provided

The miner is now configured to use the BeautifulSoup scraper with dynamic desirability sources, which should resolve 403 errors and improve data quality for better ranking on subnet 13.
