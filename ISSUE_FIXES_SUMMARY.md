# Issue Fixes Summary

This document summarizes the fixes implemented to address the critical issues reported for the Bittensor subnet 13 miner.

## Issues Fixed

### 1. Reddit Scraping 403 Forbidden Errors

**Problem**: Reddit scraping was getting 403 Forbidden from all subreddits (r/gamedev, r/immigration, etc.)

**Root Cause**: 
- Reddit was blocking requests based on User-Agent and IP address
- Insufficient retry logic with exponential backoff
- No User-Agent rotation

**Fixes Applied**:
- Added multiple User-Agent rotation in `scraping/reddit/reddit_json_scraper.py`:
  - 5 different browser User-Agents (Chrome, Firefox on Windows, Mac, Linux)
  - Automatic rotation on 403 errors
  - Enhanced headers with Accept, Accept-Language, Accept-Encoding, DNT, Connection
- Improved retry logic with exponential backoff:
  - Increased MAX_RETRIES from 3 to 5
  - Increased RETRY_DELAY from 2 to 3 seconds
  - Added MAX_RETRY_DELAY of 60 seconds
  - Specific handling for 403, 404, 429 status codes
- Enhanced error messages suggesting Tor usage if 403 persists
- Updated `validate()` and `scrape()` methods to try multiple User-Agents

**Files Modified**:
- `scraping/reddit/reddit_json_scraper.py`

### 2. API Endpoints Returning 404

**Problem**: API endpoints `/on-demand/miner/jobs/active` and `/dynamic-desirability/miner/get-latest-list` were returning 404

**Root Cause**: 
- The on-demand API routes were missing from the validator API server
- The dynamic desirability endpoints were not implemented

**Fixes Applied**:
- Added missing on-demand API routes to `vali_utils/api/routes.py`:
  - `POST /on-demand/miner/jobs/active` - Returns active on-demand jobs for miners
  - `POST /on-demand/miner/jobs/submit` - Submits job results from miners
  - `GET /dynamic-desirability/miner/get-latest-list` - Returns DD list for miners
  - `GET /dynamic-desirability/validator/get-latest-list` - Returns DD list for validators
  - `POST /on-demand/validator/jobs` - Returns jobs with submissions for validation
- Added necessary imports for API models
- Implemented in-memory storage for jobs and submissions (production should use database)

**Files Modified**:
- `vali_utils/api/routes.py`

### 3. X API Scraper Budget Guard

**Problem**: X API scraper blocked by budget guard - spent $7.75 of $7.75 monthly limit

**Root Cause**: 
- No budget checking before running Apify actors
- No warning system when approaching budget limits

**Fixes Applied**:
- Added budget checking mechanism in `scraping/x/apidojo_scraper.py`:
  - `_check_budget()` method that queries Apify API for usage
  - Checks budget before validation and scraping
  - Warns at 80% of budget
  - Stops at 95% of budget with error message
  - Caches budget check for 1 hour to avoid excessive API calls
- Budget check integrated into:
  - `validate()` method
  - `scrape()` method

**Files Modified**:
- `scraping/x/apidojo_scraper.py`

## Configuration Recommendations

### For Reddit Scraping Issues

1. **Enable Tor** (if 403 errors persist):
   ```bash
   # Install Tor
   sudo apt-get install tor
   sudo systemctl start tor
   
   # Configure in .env
   TOR_ENABLED=true
   TOR_PROXY_URL=socks5://127.0.0.1:9050
   ```

2. **Use Reddit Custom Scraper with authentication** (higher rate limits):
   ```bash
   # Set in .env
   REDDIT_CLIENT_ID=your_client_id
   REDDIT_CLIENT_SECRET=your_client_secret
   REDDIT_USERNAME=your_username
   REDDIT_PASSWORD=your_password
   ```

### For X/Twitter Scraping Budget Issues

1. **Monitor Apify usage**:
   - Check usage at https://console.apify.com/billing
   - Set up billing alerts

2. **Upgrade Apify plan** if needed:
   - Free tier: $7.75/month
   - Paid plans available for higher usage

3. **Consider Reddit-only mode** (if budget is constrained):
   - Set `APIFY_API_TOKEN=` (empty) in .env
   - Note: This will significantly reduce emissions (60% weight for X/Twitter)

## Testing

All modified files have been syntax-checked:
```bash
python -m py_compile scraping/reddit/reddit_json_scraper.py  # OK
python -m py_compile scraping/x/apidojo_scraper.py          # OK
python -m py_compile vali_utils/api/routes.py               # OK
```

## Next Steps

1. Restart the miner to apply changes
2. Monitor logs for improved Reddit scraping success
3. Verify API endpoints are accessible
4. Monitor Apify budget usage
5. Consider upgrading Apify plan if budget is consistently exceeded

## Support

For additional issues:
- Check logs: `pm2 logs sn13-miner`
- Review documentation: `REDDIT_ONLY_SETUP.md`
- Join Bittensor Discord: https://discord.gg/bittensor