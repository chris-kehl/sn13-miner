#!/usr/bin/env python3
"""
Fetch the live SN13 dynamic desirability list and update scraping_config.json.

Exit codes:
  0 — config unchanged (miner does not need to restart)
  1 — config was updated (miner should restart)
"""
import asyncio
import hashlib
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = REPO_ROOT / "scraping/config/scraping_config.json"
DEFAULT_JSON = REPO_ROOT / "dynamic_desirability/default.json"
API_BASE = "https://data-universe-api.api.macrocosmos.ai"

REDDIT_CADENCE = 30
REDDIT_MAX_ENTITIES = 1000
YOUTUBE_CADENCE = 3600
YOUTUBE_MAX_ENTITIES = 100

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


def _config_hash(config: dict) -> str:
    return hashlib.md5(json.dumps(config, sort_keys=True).encode()).hexdigest()


def _supported_scrapers() -> set:
    """Return the set of scraper_id enum values this checkout's pydantic schema
    accepts. Different forks of macrocosm-os/data-universe ship different
    enum variants (e.g. YouTube.rss is only present on certain forks). Falling
    back to a permissive default keeps the script working if the import fails."""
    try:
        from scraping.scraper import ScraperId
        return {e.value for e in ScraperId}
    except Exception:
        return {"Reddit.json", "Reddit.custom", "Reddit.mc", "X.flash",
                "X.apidojo", "X.microworlds", "X.quacker"}


def _build_config(reddit_labels: list, existing: dict | None = None) -> dict:
    """Build a fresh scraping_config dict.

    The DD refresh only owns the Reddit.json and YouTube.rss entries.
    Any other scrapers the operator has manually configured (X.apidojo,
    X.microworlds, etc.) are PRESERVED from `existing` so a periodic
    refresh doesn't silently disable them.
    """
    supported = _supported_scrapers()
    scraper_configs = [
        {
            "scraper_id": "Reddit.json",
            "cadence_seconds": REDDIT_CADENCE,
            "labels_to_scrape": [
                {
                    "label_choices": reddit_labels,
                    "max_data_entities": REDDIT_MAX_ENTITIES
                }
            ]
        }
    ]
    if "YouTube.rss" in supported:
        scraper_configs.append({
            "scraper_id": "YouTube.rss",
            "cadence_seconds": YOUTUBE_CADENCE,
            "labels_to_scrape": [
                {
                    "label_choices": group,
                    "max_data_entities": YOUTUBE_MAX_ENTITIES
                }
                for group in YOUTUBE_LABEL_GROUPS
            ]
        })

    # Preserve manually-configured scrapers (anything not in the managed set).
    managed_ids = {"Reddit.json", "YouTube.rss"}
    if existing:
        for s in existing.get("scraper_configs", []):
            sid = s.get("scraper_id") if isinstance(s, dict) else None
            if sid and sid not in managed_ids and sid in supported:
                scraper_configs.append(s)
    return {"scraper_configs": scraper_configs}


def _labels_from_default() -> list:
    with open(DEFAULT_JSON) as f:
        jobs = json.load(f)
    labels = [
        j["params"]["label"] for j in jobs
        if j["params"].get("platform") == "reddit" and j["params"].get("label")
    ]
    return sorted(set(labels), key=str.casefold)


async def _fetch_reddit_labels() -> list:
    import os
    import uuid
    import base64
    from hashlib import sha256
    import bittensor as bt
    import httpx
    from common.api_client import DynamicDesirabilityList

    wallet_name = os.getenv("MINER_WALLET_NAME", "validator")
    hotkey_name = os.getenv("MINER_HOTKEY_NAME", "sn13_hotkey")
    wallet = bt.wallet(name=wallet_name, hotkey=hotkey_name)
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

    entries = [e for e in dd_list.entries if e.platform == "reddit" and e.label]
    entries.sort(key=lambda e: (e.weight or 1.0), reverse=True)
    return [e.label for e in entries]


def main() -> int:
    old_hash = None
    existing_cfg = None
    if CONFIG_PATH.exists():
        try:
            with open(CONFIG_PATH) as f:
                existing_cfg = json.load(f)
            old_hash = _config_hash(existing_cfg)
        except Exception:
            existing_cfg = None

    api_failed = False
    try:
        labels = asyncio.run(_fetch_reddit_labels())
        if not labels:
            raise ValueError("API returned empty label list")
        print(f"[update_config] Fetched {len(labels)} Reddit labels from desirability API")
    except Exception as e:
        api_failed = True
        labels = []
        print(f"[update_config] API fetch failed ({e})")

    if api_failed:
        # Preserve a previously-good scraping_config.json instead of clobbering
        # it with the static default.json bundle. The default list is only ~10
        # labels, so falling back to it would shrink a healthy DD-fetched config
        # by 30x+. Only seed from default.json when no config exists yet.
        if CONFIG_PATH.exists() and old_hash is not None:
            print("[update_config] preserving existing scraping_config.json")
            return 0
        labels = _labels_from_default()
        print(f"[update_config] no existing config — seeding from default.json ({len(labels)} labels)")

    new_config = _build_config(labels, existing=existing_cfg)
    new_hash = _config_hash(new_config)

    if new_hash == old_hash:
        print("[update_config] scraping_config.json unchanged")
        return 0

    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(CONFIG_PATH, "w") as f:
        json.dump(new_config, f, indent=4)
    _n_other = len([
        s for s in new_config["scraper_configs"]
        if s.get("scraper_id") not in {"Reddit.json", "YouTube.rss"}
    ])
    if _n_other:
        print(
            f"[update_config] scraping_config.json updated — {len(labels)} Reddit "
            f"labels, {_n_other} preserved manual scraper(s)"
        )
    else:
        print(f"[update_config] scraping_config.json updated — {len(labels)} Reddit labels")
    return 1


if __name__ == "__main__":
    sys.exit(main())
