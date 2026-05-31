# BeautifulSoup Reddit Scraper

This document describes the new BeautifulSoup-based Reddit scraper that replaces the JSON API scraper to resolve 403 Forbidden errors.

## Overview

The `RedditBS4Scraper` uses BeautifulSoup to parse Reddit's HTML content instead of the JSON API, which helps avoid 403 Forbidden errors that occur when Reddit blocks API requests.

## Features

- **HTML Parsing**: Uses BeautifulSoup to parse Reddit web pages
- **Dynamic Desirability Integration**: Fetches data from sources defined in the dynamic desirability list
- **Tor Support**: Optional Tor proxy routing for enhanced privacy and IP rotation
- **Rate Limiting**: Built-in delays and retry logic to avoid being blocked
- **NSFW Filtering**: Automatically filters NSFW content with media

## Installation

The BeautifulSoup scraper requires the following dependencies (already added to requirements.txt):

```bash
pip install beautifulsoup4==4.12.3 lxml==5.2.2
```

## Configuration

### 1. Update Scraping Configuration

The scraper is configured in `scraping/config/scraping_config.json`:


{
    "scraper_configs": [
        {
            "scraper_id": "Reddit.bs4",
            "cadence_seconds": 60,
            "labels_to_scrape": [
                {
                    "label_choices": [
                        "r/Bitcoin",
                        "r/BitcoinCash",
                        "r/Bittensor_",
                        ...
                    ],
                    "max_data_entities": 50,
                    "max_age_hint_minutes": 1440
                }
            ]
        }
    ]
}
```

### 2. Fetch Dynamic Desirability List

To update the scraper with the latest dynamic desirability sources:

```bash
python scripts/fetch_dynamic_desirability.py
```

This will:
1. Load the dynamic desirability list from `dynamic_desirability/default.json`
2. Filter for Reddit sources with weight >= 0.7
3. Update the scraping configuration

### 3. Optional: Enable Tor

For enhanced privacy and to avoid rate limiting:

```bash
# Install Tor
sudo apt-get install tor
sudo systemctl start tor

# Configure in .env
TOR_ENABLED=true
TOR_PROXY_URL=socks5://127.0.0.1:9050
```

## Usage

### Running the Miner

After configuration, run the miner as usual:

```bash
export $(cat .env | xargs)
python ./neurons/miner.py --wallet.name your-wallet --wallet.hotkey your-hotkey --netuid 13
```

### Testing the Scraper

To test the BeautifulSoup scraper:

```python
import asyncio
from scraping.reddit.reddit_bs4_scraper import RedditBS4Scraper
from scraping.scraper import ScrapeConfig
from common.date_range import DateRange
import datetime as dt

async def test_scraper():
    scraper = RedditBS4Scraper()
    
    config = ScrapeConfig(
        entity_limit=10,
        date_range=DateRange(
            start=dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=24),
            end=dt.datetime.now(dt.timezone.utc)
        ),
        labels=[DataLabel(value="r/Bitcoin")]
    )
    
    entities = await scraper.scrape(config)
    print(f"Scraped {len(entities)} entities")
    
    for entity in entities[:3]:
        print(f"  - {entity.uri}: {entity.content_size_bytes} bytes")

asyncio.run(test_scraper())
```

## How It Works

1. **HTML Fetching**: The scraper makes HTTP requests to Reddit subreddit pages
2. **Parsing**: BeautifulSoup parses the HTML to extract post data
3. **Data Extraction**: Post ID, title, author, content, timestamps, and scores are extracted
4. **Filtering**: NSFW content with media is filtered out
5. **Conversion**: Data is converted to `RedditContent` objects and then to `DataEntity` objects

## Comparison with JSON Scraper

| Feature | JSON Scraper | BS4 Scraper |
|---------|--------------|-------------|
| API Type | Reddit JSON API | HTML Web Scraping |
| 403 Errors | Common | Rare |
| Rate Limits | Strict | More lenient |
| Data Completeness | Full | Partial (web-visible only) |
| Tor Support | Yes | Yes |
| Speed | Fast | Slower (HTML parsing) |

## Troubleshooting

### 403 Errors Still Occurring

If you still see 403 errors:

1. Enable Tor proxy in `.env`
2. Increase `REQUEST_DELAY` in the scraper
3. Check if Reddit is blocking your IP range

### No Data Being Scraped

If no data is being scraped:

1. Check logs for parsing errors
2. Verify subreddit names are correct
3. Ensure the subreddit is public and accessible
4. Check if Reddit has changed their HTML structure

### Performance Issues

If scraping is too slow:

1. Reduce `max_data_entities` in config
2. Increase `cadence_seconds` to scrape less frequently
3. Consider using multiple miners with different IP addresses

## Migration from JSON Scraper

To migrate from the JSON scraper to the BS4 scraper:

1. Update `scraping/config/scraping_config.json` to use `Reddit.bs4` instead of `Reddit.json`
2. Run `python scripts/fetch_dynamic_desirability.py` to update sources
3. Restart the miner
4. Monitor logs to ensure successful scraping

## Support

For issues specific to the BeautifulSoup scraper:

1. Check the main repository: https://github.com/macrocosm-os/data-universe
2. Review the scraping logs: `pm2 logs sn13-miner`
3. Join the Bittensor Discord: https://discord.gg/bittensor
