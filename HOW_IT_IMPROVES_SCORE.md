# How monitor_and_improve.py Improves Your Miner Score

This document explains exactly how the `monitor_and_improve.py` script actively improves your Bittensor Subnet 13 miner ranking.

## Overview

The script implements a **continuous improvement loop** that:
1. **Monitors** current performance via S3 validation testing
2. **Analyzes** issues (duplicate rate, data volume, job match rate)
3. **Takes corrective actions** automatically
4. **Restarts the miner** to apply changes
5. **Repeats** the cycle every 30 minutes

## Active Score Improvement Mechanisms

### 1. Duplicate Rate Management

**Problem**: High duplicate rate (>5%) causes validation failures and reduces your score.

**How it works**:
- S3 validation detects duplicate rate > 5%
- Script automatically increases Reddit scraping cadence (less frequent scraping)
- This reduces the chance of collecting duplicate content
- Cadence increases by 30 seconds, up to a maximum of 120 seconds

**Code location**: `improve_based_on_s3_validation()` function, lines 356-365

**Impact**: Improves validation compliance and job match rate

### 2. Data Volume Optimization

**Problem**: Low data volume (<50,000 entities) results in lower effective size and poor ranking.

**How it works**:
- S3 validation detects total entities < 50,000
- Script automatically increases `max_data_entities` by 25%
- This allows each scraping job to collect more data
- Maximum capped at 200 to avoid overwhelming APIs

**Code location**: `improve_based_on_s3_validation()` function, lines 367-377

**Impact**: Increases total data collected, boosting effective size for competition scoring

### 3. Job Match Rate Improvement

**Problem**: Low job match rate (<95%) means your data doesn't align with what validators are requesting.

**How it works**:
- S3 validation detects job match rate < 95%
- Script automatically reduces `max_age_hint_minutes`
- This ensures you collect fresher, more recent data
- Age hint reduced by 4 hours (240 minutes), minimum 12 hours (720 minutes)

**Code location**: `improve_based_on_s3_validation()` function, lines 379-389

**Impact**: Better alignment with current validator job requirements

### 4. Coverage Enhancement

**Problem**: Missing high-value sources reduces job coverage and effective size.

**How it works**:
- S3 validation detects coverage < 100%
- Script automatically adds missing high-value Reddit subreddits and X hashtags
- Uses the existing `ensure_all_desirable_labels()` function
- Adds sources with desirability 1.0 (highest value)

**Code location**: `improve_based_on_s3_validation()` function, lines 391-394

**Impact**: Increases coverage ratio, which quadratically boosts effective size

### 5. Critical Rank Recovery

**Problem**: Rank in bottom 20% risks delisting.

**How it works**:
- S3 validation detects total entities < 20,000 (critically low)
- Script aggressively increases `max_data_entities` by 50
- Maximum capped at 250 for rapid volume boost
- This is in addition to the standard 25% increase

**Code location**: `improve_based_on_s3_validation()` function, lines 396-404

**Impact**: Rapid data volume increase to climb out of bottom 20%

## The Improvement Loop

```
┌─────────────────────────────────────────────────────────────┐
│  Step 1: Monitor (Every 30 minutes)                        │
│  • Check metagraph status (rank, incentive, emission)      │
│  • Analyze database statistics                             │
│  • Parse logs for errors and rate limits                   │
│  • Run S3 validation test                                    │
└──────────────────────┬────────────────────────────────────┘
                       │
                       ▼
┌─────────────────────────────────────────────────────────────┐
│  Step 2: Analyze (Automatic)                               │
│  • Identify issues from S3 validation results                │
│  • Calculate effective size and coverage                   │
│  • Compare against validation thresholds                     │
└──────────────────────┬────────────────────────────────────┘
                       │
                       ▼
┌─────────────────────────────────────────────────────────────┐
│  Step 3: Improve (Automatic)                               │
│  • Adjust scraping cadence to reduce duplicates              │
│  • Increase max_data_entities to boost volume                │
│  • Reduce max_age_hint_minutes for fresher data            │
│  • Add missing high-value sources                          │
└──────────────────────┬────────────────────────────────────┘
                       │
                       ▼
┌─────────────────────────────────────────────────────────────┐
│  Step 4: Apply Changes                                       │
│  • Save updated configuration to scraping_config.json        │
│  • Restart miner via PM2 to apply changes                    │
└──────────────────────┬────────────────────────────────────┘
                       │
                       ▼
┌─────────────────────────────────────────────────────────────┐
│  Step 5: Validate (Next cycle)                               │
│  • Measure improvement in next monitoring cycle            │
│  • Continue optimization until targets are met               │
└─────────────────────────────────────────────────────────────┘
```

## S3 Validation Metrics

The script directly impacts these S3 validation metrics:

| Metric | Target | Action Taken | Code Location |
|--------|--------|--------------|---------------|
| Duplicate Rate | ≤5% | Increase cadence if >5% | Line 357-365 |
| Data Volume | >50,000 entities | Increase max_data_entities | Line 369-377 |
| Job Match Rate | ≥95% | Reduce max_age_hint_minutes | Line 381-389 |
| Coverage | >80% | Add missing sources | Line 392-394 |
| Effective Size | Maximize | All of the above | Combined |

## Configuration Changes

The script modifies `scraping/config/scraping_config.json` with these parameters:

### Reddit Scraper
- `cadence_seconds`: Adjusted based on duplicate rate
- `max_data_entities`: Increased based on data volume
- `max_age_hint_minutes`: Reduced based on job match rate

### X/Twitter Scraper
- `max_data_entities`: Increased based on data volume
- `max_age_hint_minutes`: Reduced based on job match rate

## Example Output

When improvements are applied, you'll see output like:

```
Running S3 validation test...
  S3 validation: entities=35000, coverage=100%/100%, valid=False
  S3 issues: ['Low data volume: 35000 entities (target: >50000)']
  
  Applying S3-based improvements...
    S3 improvements applied: [
      'Reddit.json: max_data_entities 150 → 188 (boost volume)',
      'X.apidojo: max_data_entities 100 → 125 (boost volume)',
      'Reddit.json: max_age_hint_minutes 1440 → 1200 (improve job match)'
    ]
  Config updated with S3 improvements (3 changes)
  Restarted sn13-miner via pm2.
```

## Continuous Improvement

The script runs continuously via cron (every 30 minutes), creating a feedback loop that:

1. **Detects** performance issues before they cause ranking drops
2. **Automatically fixes** problems without manual intervention
3. **Optimizes** configuration for maximum effective size
4. **Maintains** compliance with S3 validation requirements

This active improvement approach ensures your miner continuously adapts to network conditions and maximizes its ranking potential.

## Summary

The `monitor_and_improve.py` script improves your score by:

1. **Reducing duplicates** → Better validation compliance
2. **Increasing data volume** → Higher effective size
3. **Improving job match** → Better alignment with validator needs
4. **Expanding coverage** → More high-value data sources
5. **Recovering from critical ranks** → Aggressive volume boosts

These automated improvements work together to move your miner from rank 221 toward the target rank of 199 or above.
