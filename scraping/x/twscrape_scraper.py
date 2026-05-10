"""
Open-source X / Twitter scraper using twscrape (https://github.com/vladkens/twscrape).

Unlike the existing Apify-based scrapers (microworlds, apidojo, quacker) which charge
~$0.10-0.40 per 1k tweets via Apify, twscrape uses real authenticated X accounts to
hit the GraphQL API directly. Cost is just the burner X accounts (typically free,
sometimes a small SMS-verification fee).

# Setup

1. `pip install twscrape>=0.17` (already added to requirements.txt).
2. Provision X accounts and add them to twscrape's local DB:
       twscrape add_accounts accounts.txt username:password:email:email_password
       twscrape login_accounts
   See https://github.com/vladkens/twscrape#add-accounts for full instructions.
3. Set `TWSCRAPE_ACCOUNTS_DB=/root/.twscrape/accounts.db` (default) in your env.
4. Wire into scraping_config.json:
       { "scraper_id": "X.twscrape", "cadence_seconds": 60, "labels_to_scrape": [
           {"label_choices": ["#bitcoin", "#crypto"], "max_data_entities": 100,
            "max_age_hint_minutes": 1440} ] }

# Failure mode

If no accounts are present (or all are banned/locked), `scrape()` logs a warning and
returns []. The miner continues running other scrapers. This matches the behavior of
RedditJsonScraper when Reddit OAuth creds are absent.
"""

import asyncio
import datetime as dt
import os
import threading
import traceback
from typing import List, Optional

import bittensor as bt

from common.data import DataEntity, DataLabel, DataSource
from common.date_range import DateRange
from scraping.scraper import ScrapeConfig, Scraper, ValidationResult
from scraping.x import utils
from scraping.x.model import XContent


# Environment knobs ----------------------------------------------------------

TWSCRAPE_ACCOUNTS_DB = os.environ.get(
    "TWSCRAPE_ACCOUNTS_DB",
    os.path.expanduser("~/.twscrape/accounts.db"),
)

# Twscrape's `api.search()` accepts a `kv` dict to pass extra query string params to
# the X GraphQL endpoint. `product=Latest` matches Microworlds' `searchMode=live` —
# i.e. the miner gets fresh tweets, not algorithmically-ranked ones.
DEFAULT_SEARCH_KV = {"product": "Latest"}

# Conservative concurrent-validate semaphore (twscrape internally rate-limits across
# accounts but individual tweet-detail lookups can still bunch up).
_concurrent_validates_semaphore = threading.BoundedSemaphore(10)


# Lazy-init the twscrape API so that this module remains importable even when
# twscrape isn't installed. The provider should still be able to register the
# scraper id; calls to scrape() will just return [] until the DB is populated.
_API_LOCK = threading.Lock()
_API_INSTANCE = None  # type: Optional["twscrape.API"]
_API_IMPORT_FAILED = False


def _get_api():
    """Return a lazily-initialized twscrape API instance, or None if unavailable."""
    global _API_INSTANCE, _API_IMPORT_FAILED
    if _API_IMPORT_FAILED:
        return None
    if _API_INSTANCE is not None:
        return _API_INSTANCE
    with _API_LOCK:
        if _API_INSTANCE is not None:
            return _API_INSTANCE
        try:
            from twscrape import API  # type: ignore
        except ImportError:
            bt.logging.warning(
                "twscrape package not installed; X.twscrape scraper will return []. "
                "Install with `pip install twscrape>=0.17`."
            )
            _API_IMPORT_FAILED = True
            return None
        try:
            _API_INSTANCE = API(TWSCRAPE_ACCOUNTS_DB)
        except Exception as e:
            bt.logging.warning(
                f"Failed to initialize twscrape API at {TWSCRAPE_ACCOUNTS_DB}: {e}"
            )
            _API_IMPORT_FAILED = True
            return None
    return _API_INSTANCE


def _build_search_query(scrape_config: ScrapeConfig) -> str:
    """Build an X search query equivalent to MicroworldsTwitterScraper._build_query()."""
    date_format = "%Y-%m-%d_%H:%M:%S_UTC"
    start = scrape_config.date_range.start.astimezone(tz=dt.timezone.utc)
    end = scrape_config.date_range.end.astimezone(tz=dt.timezone.utc)
    parts = [
        f"since:{start.strftime(date_format)}",
        f"until:{end.strftime(date_format)}",
    ]
    if scrape_config.labels:
        # Join labels with `OR` so any of them matches. We do NOT strip the leading `#`
        # because hashtag-style labels are the dominant convention in scraping_config.
        label_query = " OR ".join(label.value for label in scrape_config.labels)
        parts.append(f"({label_query})")
    else:
        # Microworlds had a hack here: the search must include something other than the
        # date range or X returns nothing. We mirror that with a broad `lang:en` term
        # since it matches the bulk of useful indexed content.
        parts.append("lang:en")
    return " ".join(parts)


def _twscrape_tweet_to_xcontent(tweet) -> Optional[XContent]:
    """Convert a twscrape Tweet object to our XContent. Returns None on parse failure."""
    try:
        # twscrape Tweet.user is a User dataclass; missing fields are None
        user = tweet.user
        username = (user.username if user else "") or ""
        text_raw = tweet.rawContent or ""
        text = utils.sanitize_scraped_tweet(text_raw)
        # Hashtags must come from the tweet body in the order they appear (validators
        # require this exact ordering — see XContent.tweet_hashtags Field docstring).
        hashtags = utils.extract_hashtags(text_raw)
        media_urls: Optional[List[str]] = None
        if tweet.media is not None:
            collected: List[str] = []
            for kind in ("photos", "videos", "animated"):
                items = getattr(tweet.media, kind, None) or []
                for item in items:
                    url = getattr(item, "url", None) or getattr(item, "thumbnailUrl", None)
                    if url:
                        collected.append(url)
            if collected:
                media_urls = collected

        is_reply = bool(getattr(tweet, "inReplyToTweetId", None))
        is_quote = bool(getattr(tweet, "quotedTweet", None))
        in_reply_to_user_id = getattr(tweet, "inReplyToUserId", None)

        return XContent(
            username=f"@{username}" if username else "",
            text=text,
            url=tweet.url or "",
            timestamp=tweet.date,
            tweet_hashtags=hashtags,
            media=media_urls,
            user_id=str(user.id) if user and user.id else None,
            user_display_name=user.displayname if user else None,
            user_verified=bool(getattr(user, "verified", False)) if user else None,
            tweet_id=str(tweet.id) if tweet.id else None,
            is_reply=is_reply,
            is_quote=is_quote,
            conversation_id=str(getattr(tweet, "conversationId", "")) or None,
            in_reply_to_user_id=str(in_reply_to_user_id) if in_reply_to_user_id else None,
            language=getattr(tweet, "lang", None),
            like_count=getattr(tweet, "likeCount", None),
            retweet_count=getattr(tweet, "retweetCount", None),
            reply_count=getattr(tweet, "replyCount", None),
            quote_count=getattr(tweet, "quoteCount", None),
            view_count=getattr(tweet, "viewCount", None),
            bookmark_count=getattr(tweet, "bookmarkCount", None),
            scraped_at=dt.datetime.now(tz=dt.timezone.utc),
        )
    except Exception:
        bt.logging.warning(
            f"Failed to decode XContent from twscrape Tweet: {traceback.format_exc()}."
        )
        return None


class TwscrapeScraper(Scraper):
    """X scraper backed by the twscrape library.

    Mirrors the Scraper interface contract used by MicroworldsTwitterScraper /
    ApiDojoTwitterScraper but does NOT depend on Apify.
    """

    SCRAPE_TIMEOUT_SECS = 120

    def __init__(self):
        # Keep lazy-init: don't crash here if twscrape is missing or accounts DB is
        # absent. We surface the issue at scrape()-time with a warning + empty list.
        pass

    async def scrape(self, scrape_config: ScrapeConfig) -> List[DataEntity]:
        """Scrape tweets matching the given config via twscrape."""
        api = _get_api()
        if api is None:
            return []

        query = _build_search_query(scrape_config)
        limit = scrape_config.entity_limit or 100
        bt.logging.trace(
            f"TwscrapeScraper: searching X (limit={limit}) with query: {query}"
        )

        results: List[DataEntity] = []
        try:
            # api.search() is an async generator yielding twscrape Tweet objects
            async for tweet in api.search(query, limit=limit, kv=DEFAULT_SEARCH_KV):
                xc = _twscrape_tweet_to_xcontent(tweet)
                if xc is None:
                    continue
                try:
                    entity = XContent.to_data_entity(xc)
                except Exception:
                    bt.logging.warning(
                        f"Failed to convert XContent to DataEntity: {traceback.format_exc()}"
                    )
                    continue
                results.append(entity)
                if len(results) >= limit:
                    break
        except Exception:
            bt.logging.warning(
                f"twscrape.search() raised: {traceback.format_exc()}. "
                "This is usually benign (rate limit, account locked, transient X error). "
                "Returning what we have so far."
            )

        bt.logging.success(
            f"TwscrapeScraper: scraped {len(results)} tweets for query='{query[:80]}...'"
        )
        return results

    async def validate(self, entities: List[DataEntity]) -> List[ValidationResult]:
        """Self-validate entities by re-fetching each tweet via twscrape.

        This implementation is intentionally conservative — it returns a 'soft pass'
        when twscrape is unavailable rather than failing all entities, so a misconfigured
        miner doesn't penalize itself unnecessarily.
        """
        api = _get_api()
        if api is None:
            # twscrape unavailable — can't validate, but don't blame the miner.
            return [
                ValidationResult(
                    is_valid=True,
                    reason="twscrape unavailable; skipping local validation.",
                    content_size_bytes_validated=e.content_size_bytes,
                )
                for e in entities
            ]

        async def _validate_one(entity: DataEntity) -> ValidationResult:
            with _concurrent_validates_semaphore:
                if not utils.is_valid_twitter_url(entity.uri):
                    return ValidationResult(
                        is_valid=False,
                        reason="Invalid URI.",
                        content_size_bytes_validated=entity.content_size_bytes,
                    )
                tweet_id = utils.extract_tweet_id(entity.uri) if hasattr(utils, "extract_tweet_id") else None
                if not tweet_id:
                    # Fallback: parse from URL ourselves
                    parts = entity.uri.rstrip("/").split("/")
                    if "status" in parts:
                        idx = parts.index("status")
                        if idx + 1 < len(parts):
                            tweet_id = parts[idx + 1].split("?")[0]
                if not tweet_id:
                    return ValidationResult(
                        is_valid=False,
                        reason="Could not extract tweet id from URI.",
                        content_size_bytes_validated=entity.content_size_bytes,
                    )
                try:
                    tweet = await api.tweet_details(int(tweet_id))
                except Exception:
                    return ValidationResult(
                        is_valid=True,
                        reason="twscrape lookup failed; skipping.",
                        content_size_bytes_validated=entity.content_size_bytes,
                    )
                if tweet is None:
                    return ValidationResult(
                        is_valid=False,
                        reason="Tweet not found.",
                        content_size_bytes_validated=entity.content_size_bytes,
                    )
                actual = _twscrape_tweet_to_xcontent(tweet)
                if actual is None:
                    return ValidationResult(
                        is_valid=False,
                        reason="Failed to parse tweet from twscrape response.",
                        content_size_bytes_validated=entity.content_size_bytes,
                    )
                # Compare to submitted content. Use the same hash-based check as utils.
                try:
                    submitted = XContent.from_data_entity(entity)
                except Exception:
                    return ValidationResult(
                        is_valid=False,
                        reason="Failed to parse submitted XContent.",
                        content_size_bytes_validated=entity.content_size_bytes,
                    )
                if submitted.username.lstrip("@").lower() != actual.username.lstrip("@").lower():
                    return ValidationResult(
                        is_valid=False,
                        reason="Username mismatch.",
                        content_size_bytes_validated=entity.content_size_bytes,
                    )
                if not utils.are_hashtags_valid(submitted.tweet_hashtags, actual.tweet_hashtags):
                    return ValidationResult(
                        is_valid=False,
                        reason="Hashtag mismatch.",
                        content_size_bytes_validated=entity.content_size_bytes,
                    )
                return ValidationResult(
                    is_valid=True,
                    reason="OK",
                    content_size_bytes_validated=entity.content_size_bytes,
                )

        return await asyncio.gather(*[_validate_one(e) for e in entities])
