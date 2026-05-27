# S3 Validation Test Script

This script evaluates a Bittensor Subnet 13 miner's performance against the official S3 validation criteria and provides actionable recommendations for ranking improvement.

## Features

- **Validation Compliance Check**: Verifies miner compliance with S3 validation requirements
- **Performance Metrics**: Calculates key metrics like duplicate rate, job match rate, and effective size
- **Configuration Analysis**: Evaluates scraping configuration coverage against high-value data sources
- **Continuous Monitoring**: Loop mode for ongoing performance tracking
- **Actionable Recommendations**: Prioritized improvement plan based on detected issues

## Requirements

- Python 3.8+
- Bittensor library (for metagraph status checking)
- SQLite database with miner data
- Scraping configuration file

## Installation

```bash
# Install bittensor if not already installed
pip install bittensor

# Make script executable
chmod +x scripts/s3_validation_test.py
```

## Usage

### Single Validation Check

```bash
python3 scripts/s3_validation_test.py --hotkey YOUR_MINER_HOTKEY
```

### Continuous Monitoring Loop

```bash
# Run every 5 minutes (300 seconds)
python3 scripts/s3_validation_test.py --hotkey YOUR_MINER_HOTKEY --loop --interval 300

# Run for a maximum of 10 iterations
python3 scripts/s3_validation_test.py --hotkey YOUR_MINER_HOTKEY --loop --interval 300 --max-iterations 10
```

### Custom Paths

```bash
python3 scripts/s3_validation_test.py \
  --hotkey YOUR_MINER_HOTKEY \
  --db-path /path/to/your/SqliteMinerStorage.sqlite \
  --config-path /path/to/your/scraping_config.json
```

## Validation Criteria

The script checks against these official S3 validation requirements:

| Check | Requirement | Threshold | Implementation |
|-------|-------------|-----------|----------------|
| Filename Format | `data_YYYYMMDD_HHMMSS_count_16hex.parquet` | Required | Pattern matching |
| Duplicate Rate | ≤5% within same job | Fail if >5% | URI deduplication |
| Scraper Success | ≥80% re-scrape success | Fail if <80% | Content verification |
| Job Match Rate | ≥95% content matches job | Fail if <95% | Label/content matching |
| File Size | 15KB - 512MB per file | Range check | Size validation |
| Bytes per Row | ≥50 B/row | Fail if <50 | Compression detection |

## Output Explanation

The script provides detailed feedback in 8 sections:

1. **Scraping Configuration**: Coverage analysis of high-value data sources
2. **Database Statistics**: Current data volume and distribution
3. **Validation Metrics**: Simulated validation results
4. **Effective Size**: Competition scoring metrics
5. **Metagraph Status**: Current ranking and performance
6. **Validation Status**: Pass/fail assessment
7. **Improvement Plan**: Prioritized recommendations

## Common Issues and Solutions

### High Duplicate Rate

**Problem**: More than 5% duplicate content
**Solution**: Implement URI tracking and deduplication in your scraping pipeline

### Low Job Match Rate

**Problem**: Less than 95% of content matches high-value jobs
**Solution**: Align your scraping configuration with the Dynamic Desirability list

### Low Data Volume

**Problem**: Insufficient data for competitive scoring
**Solution**: Increase scraping frequency or duration

### Missing High-Value Sources

**Problem**: Not scraping all desirability-1.0 sources
**Solution**: Update scraping_config.json with missing subreddits/hashtags

## Integration with Existing Infrastructure

The script integrates with:

- **SQLite Miner Storage**: Reads directly from your SqliteMinerStorage.sqlite
- **Scraping Configuration**: Analyzes scraping_config.json for coverage
- **PM2 Logs**: Can check logs for validation errors (optional)
- **Bittensor Metagraph**: Reports current ranking status

## Best Practices

1. **Run Regularly**: Execute the script after major configuration changes
2. **Monitor Continuously**: Use loop mode for ongoing performance tracking
3. **Address Priority 1 Issues**: Fix validation failures before optimizing for score
4. **Track Progress**: Compare results over time to measure improvements
5. **Update Configuration**: Keep scraping config aligned with Dynamic Desirability

## Example Output

```
Bittensor Subnet 13 Miner S3 Validation Test
================================================================================
Hotkey: 5CFK5sbPBzge4m286TcXe5hm6jb23az2dwWAUtVxwPQHtrG5
Database: ~/SqliteMinerStorage.sqlite
Config: ./scraping/config/scraping_config.json

1. Loading scraping configuration...
2. Analyzing database statistics...
   Database contains 50,000 entities
   - Reddit: 30,000 entities (15.2 MB)
   - X/Twitter: 20,000 entities (9.8 MB)

3. Evaluating scraping configuration coverage...
   Reddit coverage: 100.0% (28/28)
   X coverage: 100.0% (21/21)

4. Simulating validation metrics...
   Estimated duplicate rate: 2.1% (max allowed: 5.0%)
   Estimated job match rate: 97.5% (min required: 95.0%)
   Estimated scraper success rate: 92.3% (min required: 80.0%)

5. Calculating effective size for competition scoring...
   Total estimated rows: 50000
   Row-based size: 15.0 MB
   Effective size: 15.0 MB (with 100.0% coverage)

6. Checking metagraph status...
   UID: 42
   Rank: 150/5000 (top 97.0%)
   Incentive: 0.000123
   Emission: 0.000045 τ

7. Validation Status Assessment:
   ✓ PASS: No critical issues detected
   Your miner should pass S3 validation and receive rewards

8. Improvement Plan:
   No critical improvements needed - miner is well configured

================================================================================
Test completed. Review the results above for actionable insights.
================================================================================
```

## Troubleshooting

### ModuleNotFoundError: No module named 'bittensor'

Install bittensor:
```bash
pip install bittensor
```

### Database Not Found

Specify the correct path to your SqliteMinerStorage.sqlite:
```bash
python3 scripts/s3_validation_test.py --hotkey YOUR_HOTKEY --db-path /correct/path/to/database
```

### Permission Denied

Ensure the script has execute permissions:
```bash
chmod +x scripts/s3_validation_test.py
```

## Contributing

Feel free to submit issues or pull requests to improve this validation tool.
