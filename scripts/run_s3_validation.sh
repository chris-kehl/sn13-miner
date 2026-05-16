#!/bin/bash
# S3 Validation Test Runner
# This script runs the S3 validation test using environment variables from .env

set -e

# Get the directory where this script is located
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

# Load environment variables from .env if it exists
if [ -f "$REPO_ROOT/.env" ]; then
    echo "Loading environment from .env..."
    export $(cat "$REPO_ROOT/.env" | grep -v '^#' | xargs)
fi

# Check if MINER_HOTKEY is set
if [ -z "$MINER_HOTKEY" ]; then
    echo "Error: MINER_HOTKEY environment variable not set"
    echo "Please set it in your .env file or pass it as an argument"
    echo "Usage: $0 [HOTKEY]"
    exit 1
fi

# Use provided hotkey or default to environment variable
HOTKEY="${1:-$MINER_HOTKEY}"

# Set default paths
DB_PATH="${MINER_DB_PATH:-$HOME/SqliteMinerStorage.sqlite}"
CFG_PATH="${MINER_CFG_PATH:-$REPO_ROOT/scraping/config/scraping_config.json}"

echo "=========================================="
echo "S3 Validation Test"
echo "=========================================="
echo "Hotkey: $HOTKEY"
echo "Database: $DB_PATH"
echo "Config: $CFG_PATH"
echo "=========================================="
echo ""

# Run the validation test
python3 "$SCRIPT_DIR/s3_validation_test.py" \
    --hotkey "$HOTKEY" \
    --db-path "$DB_PATH" \
    --config-path "$CFG_PATH"

echo ""
echo "Validation test completed!"
