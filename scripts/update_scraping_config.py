#!/usr/bin/env python3
"""
Fetch the live SN13 dynamic desirability list and update scraping_config.json.

Exit codes:
  0 - config unchanged (miner does not need to restart)
  0 - config was updated successfully
"""
import asyncio
import hashlib
import json
import math
import os
import sqlite3
import sys
import datetime as dt
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

try:
    from dotenv import load_dotenv
    load_dotenv(REPO_ROOT / ".env")
except Exception:
    pass

CONFIG_PATH = REPO_ROOT / "scraping/config/scraping_config.json"
DEFAULT_JSON = REPO_ROOT / "dynamic_desirability/default.json"
TOTAL_JSON = REPO_ROOT / "dynamic_desirability/total.json"
API_BASE = "https://data-universe-api.api.macrocosmos.ai"

REDDIT_CADENCE = int(os.getenv("DD_REDDIT_CADENCE_SECONDS", "45"))
REDDIT_SCRAPER_ID = os.getenv("DD_REDDIT_SCRAPER_ID", "Reddit.json")
REDDIT_MAX_ENTITIES = 1000
REDDIT_MAX_AGE_HINT_MINUTES = int(os.getenv("DD_REDDIT_MAX_AGE_HINT_MINUTES", "1440"))
REDDIT_MAX_LABELS = int(os.getenv("DD_REDDIT_MAX_LABELS", "60"))
REDDIT_GROUPS = max(1, int(os.getenv("DD_REDDIT_GROUPS", "8")))
REDDIT_GLOBAL_GROUPS = max(0, int(os.getenv("DD_REDDIT_GLOBAL_GROUPS", "1")))
REDDIT_PORTFOLIO_OFFSET = max(0, int(os.getenv("DD_REDDIT_PORTFOLIO_OFFSET", "0")))
REDDIT_PORTFOLIO_STRIDE = max(1, int(os.getenv("DD_REDDIT_PORTFOLIO_STRIDE", "1")))
ALLOCATOR_LOOKBACK_HOURS = int(os.getenv("DD_ALLOCATOR_LOOKBACK_HOURS", "24"))
ALLOCATOR_RECENT_HOURS = int(os.getenv("DD_ALLOCATOR_RECENT_HOURS", "6"))
ALLOCATOR_DB_TIMEOUT_SECONDS = float(os.getenv("DD_ALLOCATOR_DB_TIMEOUT_SECONDS", "15"))
FLAT_RECENT_BYTES = int(os.getenv("DD_FLAT_RECENT_BYTES", "250000"))
MINER_DB_PATH = os.getenv("MINER_DB_PATH") or os.getenv("NEURON_DATABASE_NAME")
UPLOAD_STATE_FILE = os.getenv("MINER_UPLOAD_STATE_FILE")
UPLOAD_YIELD_WEIGHT = float(os.getenv("DD_UPLOAD_YIELD_WEIGHT", "12"))
UPLOAD_ZERO_PENALTY = float(os.getenv("DD_UPLOAD_ZERO_PENALTY", "18"))
X_CADENCE = int(os.getenv("DD_X_CADENCE_SECONDS", "900"))
X_MAX_ENTITIES = int(os.getenv("DD_X_MAX_ENTITIES", "30"))
X_MAX_AGE_HINT_MINUTES = int(os.getenv("DD_X_MAX_AGE_HINT_MINUTES", "1440"))
X_MAX_LABELS = int(os.getenv("DD_X_MAX_LABELS", "24"))
X_MAX_KEYWORDS = int(os.getenv("DD_X_MAX_KEYWORDS", "24"))
# Cross-miner X portfolio sharding: when running multiple miners under the same
# operator, set ``DD_X_PORTFOLIO_STRIDE`` to the number of miners and
# ``DD_X_PORTFOLIO_OFFSET`` to this miner's index (0-based). Each miner then
# scrapes a disjoint subset of the highest-DD X labels/keywords, doubling
# the operator's combined unique-data coverage versus having both miners
# scrape the same top labels.
X_PORTFOLIO_OFFSET = max(0, int(os.getenv("DD_X_PORTFOLIO_OFFSET", "0")))
X_PORTFOLIO_STRIDE = max(1, int(os.getenv("DD_X_PORTFOLIO_STRIDE", "1")))
SCHEDULED_X_SCRAPER_ID = os.getenv("DD_SCHEDULED_X_SCRAPER_ID", "X.rss")
ENABLE_SCHEDULED_X = os.getenv("DD_ENABLE_SCHEDULED_X", "false").lower() == "true"
INCLUDE_SCHEDULED_X_KEYWORDS = (
    os.getenv("DD_INCLUDE_SCHEDULED_X_KEYWORDS", "false").lower() == "true"
)
YOUTUBE_CADENCE = 3600
YOUTUBE_MAX_ENTITIES = 100
ENABLE_YOUTUBE = os.getenv("DD_ENABLE_YOUTUBE", "false").lower() == "true"

YOUTUBE_LABEL_GROUPS = [
    [
        "#ytq_iran_war", "#ytq_ukraine_war", "#ytq_geopolitics", "#ytq_world_news",
        "#ytq_business_news", "#ytq_stock_market", "#ytq_global_economy", "#ytq_energy_crisis"
    ],
    [
        "#ytq_artificial_intelligence", "#ytq_ai_news", "#ytq_machine_learning",
        "#ytq_generative_ai", "#ytq_chatgpt", "#ytq_openai", "#ytq_claude_ai", "#ytq_llm"
    ]
]

OBVIOUS_REDDIT_LABELS = {
    "r/bitcoin", "r/bittensor_", "r/cryptocurrency", "r/crypto", "r/ethereum",
    "r/solana", "r/worldnews", "r/politics", "r/technology", "r/artificial",
    "r/machinelearning", "r/wallstreetbets", "r/stocks", "r/investing",
}


def _config_hash(config: dict) -> str:
    return hashlib.md5(json.dumps(config, sort_keys=True).encode()).hexdigest()


def _dedupe_limit(values: list, limit: int) -> list:
    results = []
    seen = set()
    for value in values:
        if not value:
            continue
        key = value.casefold()
        if key in seen:
            continue
        seen.add(key)
        results.append(value)
        if len(results) >= limit:
            break
    return results


def _split_round_robin(values: list, group_count: int) -> list[list]:
    groups = [[] for _ in range(max(1, group_count))]
    for index, value in enumerate(values):
        groups[index % len(groups)].append(value)
    return [group for group in groups if group]


def _normalize_label(label: str) -> str:
    return (label or "").strip().lower()


def _guess_db_path() -> Path | None:
    candidates = [
        MINER_DB_PATH,
        str(REPO_ROOT / "SqliteMinerStorage.sqlite"),
        str(Path.home() / "sn13-miner/SqliteMinerStorage.sqlite"),
        "SqliteMinerStorage.sqlite",
    ]
    for candidate in candidates:
        if candidate and Path(candidate).exists():
            return Path(candidate)
    return None


def _guess_upload_state_path() -> Path | None:
    candidates = [
        UPLOAD_STATE_FILE,
        str(REPO_ROOT / "upload_utils/state_file_s3_partitioned.json"),
        str(REPO_ROOT / "state_file_s3_partitioned.json"),
        str(Path.home() / "sn13-miner/state_file_s3_partitioned.json"),
    ]
    for candidate in candidates:
        if candidate and Path(candidate).exists():
            return Path(candidate)
    return None


def _entry_params(entry: dict) -> dict:
    return entry.get("params") or entry


def _entry_weight(entry: dict) -> float:
    try:
        return float(entry.get("weight") or _entry_params(entry).get("weight") or 1.0)
    except Exception:
        return 1.0


def _load_upload_yield_stats(entries: list) -> dict:
    state_path = _guess_upload_state_path()
    if not state_path:
        return {}

    try:
        state = json.loads(state_path.read_text())
    except Exception as exc:
        print(f"[update_config] upload yield state unavailable ({exc})")
        return {}

    job_by_id = {
        entry.get("id"): entry
        for entry in entries
        if isinstance(entry, dict) and entry.get("id")
    }
    stats: dict[str, dict] = {}
    for job_id, job_state in state.items():
        if not isinstance(job_state, dict):
            continue
        entry = job_by_id.get(job_id)
        if not entry:
            continue
        params = _entry_params(entry)
        if (params.get("platform") or "").lower() != "reddit":
            continue
        label = params.get("label")
        if not label:
            continue
        key = _normalize_label(label)
        row = stats.setdefault(
            key,
            {
                "upload_records": 0,
                "upload_jobs": 0,
                "zero_jobs": 0,
                "weight": 0.0,
            },
        )
        records = int(job_state.get("total_records_processed") or 0)
        row["upload_records"] += records
        row["upload_jobs"] += 1
        row["weight"] = max(row["weight"], _entry_weight(entry))
        if records <= 0:
            row["zero_jobs"] += 1

    if stats:
        print(f"[update_config] loaded upload-yield feedback for {len(stats)} Reddit labels")
    return stats


def _load_label_stats() -> dict:
    db_path = _guess_db_path()
    if not db_path:
        return {}

    now = dt.datetime.now(dt.timezone.utc)
    lookback = (now - dt.timedelta(hours=ALLOCATOR_LOOKBACK_HOURS)).strftime("%Y-%m-%d %H:%M:%S+00:00")
    recent = (now - dt.timedelta(hours=ALLOCATOR_RECENT_HOURS)).strftime("%Y-%m-%d %H:%M:%S+00:00")

    try:
        deadline = dt.datetime.now(dt.timezone.utc).timestamp() + ALLOCATOR_DB_TIMEOUT_SECONDS
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=2)
        conn.set_progress_handler(
            lambda: 1 if dt.datetime.now(dt.timezone.utc).timestamp() > deadline else 0,
            1000,
        )
        cur = conn.cursor()
        cur.execute(
            """
            SELECT lower(label), COUNT(*), COALESCE(SUM(contentSizeBytes), 0), MAX(datetime)
            FROM DataEntity
            WHERE source = 1 AND datetime >= ? AND label IS NOT NULL
            GROUP BY lower(label)
            """,
            (lookback,),
        )
        stats = {
            row[0]: {
                "lookback_count": row[1],
                "lookback_bytes": row[2],
                "latest_datetime": row[3],
                "recent_bytes": 0,
            }
            for row in cur.fetchall()
        }
        cur.execute(
            """
            SELECT lower(label), COALESCE(SUM(contentSizeBytes), 0)
            FROM DataEntity
            WHERE source = 1 AND datetime >= ? AND label IS NOT NULL
            GROUP BY lower(label)
            """,
            (recent,),
        )
        for label, recent_bytes in cur.fetchall():
            stats.setdefault(label, {
                "lookback_count": 0,
                "lookback_bytes": 0,
                "latest_datetime": None,
                "recent_bytes": 0,
            })["recent_bytes"] = recent_bytes
        conn.close()
        return stats
    except Exception as exc:
        print(f"[update_config] allocator DB stats unavailable ({exc})")
        return {}


def _hours_since(value: str | None) -> float:
    if not value:
        return float(ALLOCATOR_LOOKBACK_HOURS)
    try:
        parsed = dt.datetime.fromisoformat(str(value))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.timezone.utc)
        return max(
            0.0,
            (dt.datetime.now(dt.timezone.utc) - parsed.astimezone(dt.timezone.utc)).total_seconds() / 3600,
        )
    except Exception:
        return float(ALLOCATOR_LOOKBACK_HOURS)


def _rank_reddit_labels(labels: list, weights: dict, upload_stats: dict | None = None) -> list:
    stats = _load_label_stats()
    upload_stats = upload_stats or {}
    if not stats:
        stats = {}

    def score(label: str) -> float:
        key = _normalize_label(label)
        row = stats.get(key, {})
        dd_weight = float(weights.get(key, 1.0))
        recent_bytes = int(row.get("recent_bytes") or 0)
        lookback_bytes = int(row.get("lookback_bytes") or 0)
        freshness_gap_hours = min(_hours_since(row.get("latest_datetime")), ALLOCATOR_LOOKBACK_HOURS)
        upload_row = upload_stats.get(key, {})
        uploaded_records = int(upload_row.get("upload_records") or 0)
        upload_jobs = int(upload_row.get("upload_jobs") or 0)
        zero_jobs = int(upload_row.get("zero_jobs") or 0)

        value = dd_weight * 20.0
        value += min(freshness_gap_hours, 24.0) * 1.5
        value += math.log1p(recent_bytes) * 3.0
        value += math.log1p(lookback_bytes) * 1.5
        value += math.log1p(uploaded_records) * UPLOAD_YIELD_WEIGHT

        if upload_jobs > 0 and uploaded_records <= 0:
            value -= UPLOAD_ZERO_PENALTY * min(zero_jobs, 3)
        elif upload_jobs > 0:
            value -= min(zero_jobs, 5) * 2.0

        if recent_bytes <= 0 and lookback_bytes <= 0:
            value -= 45.0
        elif recent_bytes < 50000:
            value -= 15.0

        if key in OBVIOUS_REDDIT_LABELS and recent_bytes < FLAT_RECENT_BYTES:
            value -= 30.0
        if key in OBVIOUS_REDDIT_LABELS and lookback_bytes > 5_000_000:
            value -= 12.0
        return value

    ranked = sorted(labels, key=score, reverse=True)
    if ranked != labels:
        print("[update_config] allocator reordered Reddit labels using DD weight, local yield, freshness, and upload yield")
    return ranked


def _select_reddit_portfolio(labels: list) -> list:
    if REDDIT_PORTFOLIO_STRIDE > 1:
        labels = [
            label
            for index, label in enumerate(labels)
            if index % REDDIT_PORTFOLIO_STRIDE == REDDIT_PORTFOLIO_OFFSET % REDDIT_PORTFOLIO_STRIDE
        ]
    return _dedupe_limit(labels, REDDIT_MAX_LABELS)


def _select_x_portfolio(entries: list, max_entries: int) -> list:
    """Apply optional X portfolio sharding then cap to ``max_entries``.

    ``entries`` should already be weight-sorted (highest DD weight first) so
    that the stride/offset slice still selects high-value entries. When
    ``DD_X_PORTFOLIO_STRIDE`` is 1 (default) this is just
    ``_dedupe_limit(entries, max_entries)``.
    """
    if X_PORTFOLIO_STRIDE > 1:
        entries = [
            entry
            for index, entry in enumerate(entries)
            if index % X_PORTFOLIO_STRIDE == X_PORTFOLIO_OFFSET % X_PORTFOLIO_STRIDE
        ]
    return _dedupe_limit(entries, max_entries)


def _build_config(reddit_labels: list, x_labels: list = None, x_keywords: list = None) -> dict:
    reddit_label_groups = _split_round_robin(reddit_labels, REDDIT_GROUPS)
    reddit_scrapes = [
        {
            "label_choices": group,
            "max_age_hint_minutes": REDDIT_MAX_AGE_HINT_MINUTES,
            "max_data_entities": REDDIT_MAX_ENTITIES
        }
        for group in reddit_label_groups
    ]
    reddit_scrapes.extend(
        {
            "label_choices": [],
            "max_age_hint_minutes": REDDIT_MAX_AGE_HINT_MINUTES,
            "max_data_entities": REDDIT_MAX_ENTITIES
        }
        for _ in range(REDDIT_GLOBAL_GROUPS)
    )
    scraper_configs = {
        "scraper_configs": [
            {
                "scraper_id": REDDIT_SCRAPER_ID,
                "cadence_seconds": REDDIT_CADENCE,
                "labels_to_scrape": reddit_scrapes
            }
        ]
    }

    x_label_groups = []
    if x_labels:
        x_label_groups.append({
            "label_choices": x_labels,
            "max_age_hint_minutes": X_MAX_AGE_HINT_MINUTES,
            "max_data_entities": X_MAX_ENTITIES
        })
    if INCLUDE_SCHEDULED_X_KEYWORDS and x_keywords:
        x_label_groups.append({
            "label_choices": x_keywords,
            "max_age_hint_minutes": X_MAX_AGE_HINT_MINUTES,
            "max_data_entities": X_MAX_ENTITIES
        })
    if ENABLE_SCHEDULED_X and x_label_groups:
        scraper_configs["scraper_configs"].append({
            "scraper_id": SCHEDULED_X_SCRAPER_ID,
            "cadence_seconds": X_CADENCE,
            "labels_to_scrape": x_label_groups
        })

    if ENABLE_YOUTUBE:
        scraper_configs["scraper_configs"].append(
            {
                "scraper_id": "YouTube.rss",
                "cadence_seconds": YOUTUBE_CADENCE,
                "labels_to_scrape": [
                    {
                        "label_choices": group,
                        "max_data_entities": YOUTUBE_MAX_ENTITIES
                    }
                    for group in YOUTUBE_LABEL_GROUPS
                ]
            }
        )
    return scraper_configs


def _entries_from_default() -> list:
    with open(DEFAULT_JSON) as f:
        return json.load(f)


def _entries_from_total() -> list:
    with open(TOTAL_JSON) as f:
        return json.load(f)


async def _fetch_desirability_entries() -> list:
    import uuid
    import base64
    from hashlib import sha256
    import bittensor as bt
    import httpx
    from common.api_client import DynamicDesirabilityList

    wallet = bt.wallet(
        name=os.getenv("MINER_WALLET_NAME", "validator"),
        hotkey=os.getenv("MINER_HOTKEY_NAME", "sn13_hotkey"),
    )
    keypair = wallet.hotkey

    # Build signed headers
    ts = str(int(__import__("time").time() * 1000))
    nonce = str(uuid.uuid4())
    message = f"{sha256(b'').hexdigest()}.{nonce}.{ts}"
    sig_b64 = base64.b64encode(keypair.sign(message)).decode()
    headers = {
        "X-Tao-Version": "2",
        "X-Tao-Timestamp": ts,
        "X-Tao-Nonce": nonce,
        "X-Tao-Signed-By": keypair.ss58_address,
        "X-Tao-Signature": sig_b64,
    }

    # Use Tor proxy on datacenter machines to avoid IP blocks
    proxy = None
    if os.getenv("USE_TOR_PROXY", "").lower() == "true":
        proxy = "socks5://127.0.0.1:9050"

    url = f"{API_BASE}/dynamic-desirability/miner/get-latest-list"
    async with httpx.AsyncClient(proxy=proxy, timeout=30) as http:
        resp = await http.get(url, headers=headers)
        resp.raise_for_status()
        dd_list = DynamicDesirabilityList.model_validate(resp.json())

    return [entry.model_dump() for entry in dd_list.entries]


def _split_entries(entries: list) -> tuple[list, list, list, dict]:
    sorted_entries = sorted(entries, key=_entry_weight, reverse=True)
    reddit_labels = []
    x_labels = []
    x_keywords = []
    reddit_weights = {}

    for entry in sorted_entries:
        p = _entry_params(entry)
        platform = (p.get("platform") or "").lower()
        label = p.get("label")
        keyword = p.get("keyword")
        if platform == "reddit" and label:
            reddit_labels.append(label)
            reddit_weights[_normalize_label(label)] = max(
                reddit_weights.get(_normalize_label(label), 0.0),
                _entry_weight(entry),
            )
        elif platform == "x":
            if label:
                x_labels.append(label)
            if keyword:
                x_keywords.append(keyword)

    return (
        _dedupe_limit(reddit_labels, len(reddit_labels)),
        _dedupe_limit(x_labels, X_MAX_LABELS),
        _dedupe_limit(x_keywords, X_MAX_KEYWORDS),
        reddit_weights,
    )


# Discord-recommended primary desirability source. Options:
#   total  - read dynamic_desirability/total.json (full validator aggregate).
#            This is the SN13 community-recommended setting because the
#            per-hotkey miner endpoint can return a very sparse personalised
#            list (e.g. 1 X label / 1 X keyword) while total.json contains the
#            full ~680-entry validator aggregate.
#   api    - call /dynamic-desirability/miner/get-latest-list (legacy).
#   merge  - call the API and supplement with total.json entries for
#            platforms/categories where the API came back thin.
DESIRABILITY_SOURCE = os.getenv("DD_DESIRABILITY_SOURCE", "total").lower()
# When merging or falling back, only ``total.json`` entries with weight >=
# this threshold are considered, so we don't dilute the portfolio with low-DD
# noise. Default 0.0 means "take everything".
TOTAL_MIN_WEIGHT = float(os.getenv("DD_TOTAL_MIN_WEIGHT", "0.0"))
# When the API path is selected, fall back to total.json if it produces fewer
# than this many X labels+keywords (likely indicates a personalised list).
API_X_MIN_ENTRIES = int(os.getenv("DD_API_X_MIN_ENTRIES", "5"))


def _filter_total_by_weight(entries: list, min_weight: float) -> list:
    if min_weight <= 0:
        return entries
    return [e for e in entries if _entry_weight(e) >= min_weight]


def _merge_entries(primary: list, supplement: list) -> list:
    """Append entries from ``supplement`` whose ``(platform, label|keyword)``
    key is not already present in ``primary``. Preserves primary ordering /
    weights (primary entries always win on conflict)."""
    seen = set()
    for entry in primary:
        p = _entry_params(entry)
        platform = (p.get("platform") or "").lower()
        key = (platform, p.get("label"), p.get("keyword"))
        seen.add(key)
    merged = list(primary)
    for entry in supplement:
        p = _entry_params(entry)
        platform = (p.get("platform") or "").lower()
        key = (platform, p.get("label"), p.get("keyword"))
        if key in seen:
            continue
        seen.add(key)
        merged.append(entry)
    return merged


def main() -> int:
    old_hash = None
    if CONFIG_PATH.exists():
        try:
            with open(CONFIG_PATH) as f:
                old_hash = _config_hash(json.load(f))
        except Exception:
            pass

    entries: list | None = None
    source_used: str = ""

    if DESIRABILITY_SOURCE == "total":
        if TOTAL_JSON.exists():
            entries = _filter_total_by_weight(
                _entries_from_total(), TOTAL_MIN_WEIGHT
            )
            source_used = "total.json"
        elif DEFAULT_JSON.exists():
            entries = _entries_from_default()
            source_used = "default.json"
            print(
                "[update_config] total.json missing - falling back to default.json"
            )
        else:
            print("[update_config] no local DD files found - trying API")

    if entries is None and DESIRABILITY_SOURCE in ("total", "api", "merge"):
        try:
            api_entries = asyncio.run(_fetch_desirability_entries())
            if not api_entries:
                raise ValueError("API returned empty list")
            if DESIRABILITY_SOURCE == "merge" and TOTAL_JSON.exists():
                total_entries = _filter_total_by_weight(
                    _entries_from_total(), TOTAL_MIN_WEIGHT
                )
                entries = _merge_entries(api_entries, total_entries)
                source_used = "api+total.json"
            else:
                entries = api_entries
                source_used = "api"
                if DESIRABILITY_SOURCE == "api":
                    # Auto-supplement if API came back thin on X (very common
                    # for hotkeys without explicit X allocations on Gravity).
                    x_count = sum(
                        1
                        for e in api_entries
                        if (_entry_params(e).get("platform") or "").lower() == "x"
                    )
                    if x_count < API_X_MIN_ENTRIES and TOTAL_JSON.exists():
                        total_entries = _filter_total_by_weight(
                            _entries_from_total(), TOTAL_MIN_WEIGHT
                        )
                        entries = _merge_entries(api_entries, total_entries)
                        source_used = f"api+total.json (api had only {x_count} X entries)"
        except Exception as e:
            if TOTAL_JSON.exists():
                print(
                    f"[update_config] API fetch failed ({e}) - using cached total.json"
                )
                entries = _filter_total_by_weight(
                    _entries_from_total(), TOTAL_MIN_WEIGHT
                )
                source_used = "total.json (api failed)"
            elif CONFIG_PATH.exists():
                print(
                    f"[update_config] API fetch failed ({e}) - preserving existing config"
                )
                return 0
            else:
                print(
                    f"[update_config] API fetch failed ({e}) - using default.json"
                )
                entries = _entries_from_default()
                source_used = "default.json (api failed)"

    if entries is None:
        print(
            "[update_config] no desirability source available - preserving existing config"
        )
        return 0

    reddit_labels, x_labels, x_keywords, reddit_weights = _split_entries(entries)
    if not reddit_labels:
        # Last-ditch supplement if whatever source we picked produced no Reddit.
        if TOTAL_JSON.exists():
            entries = _merge_entries(entries, _entries_from_total())
            reddit_labels, x_labels, x_keywords, reddit_weights = _split_entries(
                entries
            )
            source_used = f"{source_used}+total.json (no reddit labels)"
        if not reddit_labels:
            print(
                "[update_config] no Reddit labels resolved - preserving existing config"
            )
            return 0

    print(
        "[update_config] Resolved "
        f"{len(reddit_labels)} Reddit labels, {len(x_labels)} X labels, "
        f"{len(x_keywords)} X keywords from {source_used}"
    )

    upload_stats = _load_upload_yield_stats(entries)
    reddit_labels = _select_reddit_portfolio(
        _rank_reddit_labels(reddit_labels, reddit_weights, upload_stats)
    )
    x_labels = _select_x_portfolio(x_labels, X_MAX_LABELS)
    x_keywords = _select_x_portfolio(x_keywords, X_MAX_KEYWORDS)
    new_config = _build_config(reddit_labels, x_labels, x_keywords)
    new_hash = _config_hash(new_config)

    if new_hash == old_hash:
        print("[update_config] scraping_config.json unchanged")
        return 0

    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(CONFIG_PATH, "w") as f:
        json.dump(new_config, f, indent=4)
    print(
        "[update_config] scraping_config.json updated - "
        f"{len(reddit_labels)} Reddit labels, {len(x_labels)} X labels, "
        f"{len(x_keywords)} X keywords"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
