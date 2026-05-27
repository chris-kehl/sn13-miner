# Reddit-Only Miner Setup Guide

This guide explains how to run the Bittensor SN13 Data Universe miner in **Reddit-only mode**, which requires no Apify API token and can optionally use Tor for enhanced privacy.

## Overview

**⚠️ WARNING**: Reddit-only mode will result in **minimal or no emissions**. The SN13 scoring system weights Reddit at 60% and X/Twitter at 40%. Without X/Twitter data, your effective size and coverage will be significantly reduced, resulting in minimal or no emissions. This mode is only recommended for testing or if you cannot obtain an Apify API token.

Running in Reddit-only mode means:
- ✅ No Apify API token required (saves $$$)
- ✅ Scrape Reddit data using public JSON API
- ✅ Optional authenticated scraping for higher rate limits
- ✅ Optional Tor routing for privacy and IP rotation
- ❌ **No X/Twitter data (results in ~60% lower emissions)**

## Quick Start

### 1. Configure Environment Variables

```bash
cp .env.example .env
nano .env
```

Fill in at minimum:
```bash
# Required
MINER_HOTKEY=your_hotkey_here

# Optional but recommended for higher rate limits
REDDIT_CLIENT_ID=your_reddit_client_id
REDDIT_CLIENT_SECRET=your_reddit_client_secret
REDDIT_USERNAME=your_reddit_username
REDDIT_PASSWORD=your_reddit_password
```

### 2. Run the Miner

```bash
# Export environment variables
export $(cat .env | xargs)

# Run the miner
python ./neurons/miner.py --wallet.name your-wallet --wallet.hotkey your-hotkey --netuid 13
```

## Reddit Authentication Setup

### Creating a Reddit App

1. Go to https://www.reddit.com/prefs/apps
2. Click "Create App" or "Create Another App"
3. Fill in the details:
   - **Name**: YourAppName (can be anything)
   - **App type**: Select "script"
   - **Description**: Optional
   - **About URL**: http://localhost (placeholder)
   - **Redirect URI**: http://localhost (placeholder)
4. Click "Create app"
5. Copy the credentials:
   - **Client ID**: The string under the app name (looks like: AbC123xYz)
   - **Client Secret**: The secret displayed when you click "edit"

### Using the Credentials

Add these to your `.env` file:
```bash
REDDIT_CLIENT_ID=AbC123xYz
REDDIT_CLIENT_SECRET=your_secret_here
REDDIT_USERNAME=your_reddit_username
REDDIT_PASSWORD=your_reddit_password
```

## Tor Setup (Optional but Recommended)

Tor provides:
- IP address rotation (helps avoid rate limits)
- Enhanced privacy
- Access to Reddit in regions where it may be blocked

### Installing Tor

**Ubuntu/Debian:**
```bash
sudo apt-get update
sudo apt-get install tor
sudo systemctl start tor
sudo systemctl enable tor
```

**macOS:**
```bash
brew install tor
brew services start tor
```

**Windows:**
Download and install Tor Browser or Tor service from https://www.torproject.org/

### Configuring Tor

1. Verify Tor is running:
   ```bash
   curl --socks5 127.0.0.1:9050 https://check.torproject.org
   ```

2. Enable Tor in your `.env`:
   ```bash
   TOR_ENABLED=true
   TOR_PROXY_URL=socks5://127.0.0.1:9050
   ```

3. Restart your miner

### Troubleshooting Tor

**Connection refused error:**
- Ensure Tor service is running: `sudo systemctl status tor`
- Check the SOCKS port: `grep SocksPort /etc/tor/torrc`

**Reddit blocking Tor exit nodes:**
- Reddit may block some Tor exit nodes. Try restarting Tor to get a new circuit.
- If using authenticated scraping, Reddit may send a verification email when logging in via Tor. Check your email and verify the login.

**Slow performance:**
- Tor is inherently slower than direct connections. This is normal.
- Consider using Tor only if you encounter rate limits without it.

## Scraping Configuration

The Reddit-only scraping configuration is in `scraping/config/scraping_config.json`:


{
    "scraper_configs": [
        {
            "scraper_id": "Reddit.json",
            "cadence_seconds": 30,
            "labels_to_scrape": [
                {
                    "label_choices": [
                        "r/Bitcoin",
                        "r/BitcoinCash",
                        "r/Bittensor_",
                        ...
                    ],
                    "max_data_entities": 100,
                    "max_age_hint_minutes": 1440
                }
            ]
        }
    ]
}
```

### Tuning Parameters

- **cadence_seconds**: How often to scrape (default: 30s). Increase if hitting rate limits.
- **max_data_entities**: Max posts to fetch per scrape (default: 100)
- **max_age_hint_minutes**: How old data can be (default: 1440 = 24 hours)

## Monitoring

Use the monitoring script to track performance:

```bash
python scripts/monitor_and_improve.py
```

This will:
- Check your miner's rank and incentive
- Analyze database statistics
- Run S3 validation tests
- Automatically adjust configuration for better performance

## Rate Limits

### Without Authentication (Public API)
- ~30 requests per minute per IP
- Lower limits for POST actions

### With Authentication (PRAW)
- ~60 requests per minute per OAuth client
- Higher limits for authenticated users

### With Tor
- Rate limits apply per exit node
- Tor automatically rotates circuits, giving you different exit nodes
- Reddit may impose additional verification for Tor users

## Security Best Practices

1. **Never commit credentials**: Always use `.env` file (it's in `.gitignore`)
2. **Use a dedicated Reddit account**: Don't use your personal Reddit account
3. **Enable 2FA on Reddit**: If available, enable two-factor authentication
4. **Monitor account activity**: Check for unauthorized logins
5. **Use Tor for additional privacy**: Especially if running multiple miners

## Troubleshooting

### "429 Too Many Requests" Error
- Increase cadence_seconds in scraping_config.json
- Enable Tor to rotate IP addresses
- Use authenticated scraping (higher rate limits)

### "Invalid Credentials" Error
- Double-check your Reddit app credentials
- Ensure the app is set to "script" type
- Verify username and password are correct

### No Data Being Scraped
- Check logs: `pm2 logs sn13-miner`
- Verify subreddit names are correct (case-sensitive)
- Ensure subreddits are not private/quarantined

### Database Issues
- Check database path in `.env`
- Ensure sufficient disk space
- Verify write permissions

## Comparison: Reddit-Only vs Full Mode

| Feature | Reddit-Only | Full Mode |
|---------|-------------|-----------|
| Apify Token Required | ❌ No | ✅ Yes |
| X/Twitter Data | ❌ No | ✅ Yes |
| Reddit Data | ✅ Yes | ✅ Yes |
| YouTube Data | ❌ No | ✅ Yes |
| Data Diversity | Lower | Higher |
| Monthly Cost | Free | ~$50-200 |
| **Expected Emissions** | **~0-10%** | **100%** |
| **Ranking Potential** | **Poor (risk of delisting)** | **Good** |

## Support

For issues specific to Reddit-only mode:
1. Check the main repository: https://github.com/macrocosm-os/data-universe
2. Review SN13 documentation: https://github.com/chris-kehl/sn13-miner
3. Join the Bittensor Discord: https://discord.gg/bittensor

## Migration from Full Mode

If you previously ran with Apify:
1. Remove APIFY_API_TOKEN from `.env`
2. The miner will automatically use Reddit-only configuration
3. Existing data in your database is preserved
4. Monitor your ranking to assess impact

---

**⚠️ CRITICAL WARNING**: Reddit-only mode will result in **minimal or no emissions** due to the SN13 scoring system. The network weights Reddit at 60% and X/Twitter at 40%. Without X/Twitter data, your effective size and coverage will be significantly reduced. **This mode is only recommended for testing or if you cannot obtain an Apify API token.**

To restore emissions, you MUST:
1. Sign up for Apify at https://console.apify.com/
2. Get an API token from Settings -> Integrations
3. Add `APIFY_API_TOKEN=your_token` to your `.env` file
4. Ensure the X.apidojo scraper is in your `scraping/config/scraping_config.json`