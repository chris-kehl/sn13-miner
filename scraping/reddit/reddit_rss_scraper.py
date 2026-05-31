"""Reddit RSS scraper - drop-in replacement for RedditJsonScraper.

Background
----------
As of ~2026-05-29, Reddit started returning HTTP 403 to ALL anonymous requests
against its public ``*.json`` endpoints from datacenter IPs (verified from
multiple hosts and Tor exit nodes). This broke the JSON-API-based scrapers in
this repo and rendered both scheduled and on-demand Reddit scrapes unusable.

However Reddit's ``*.rss`` (Atom) endpoints continue to return HTTP 200 with
real, fresh data from the exact same network locations. This module switches
all listing/search/user fetches to RSS to restore Reddit data flow without
requiring any Reddit-account or OAuth-app credentials.

What this scraper handles
-------------------------
* ``scrape``           -> ``/r/<sub>/new.rss``, ``/r/<sub>/comments.rss``
* ``on_demand_scrape`` -> ``/search.rss``, ``/user/<x>/submitted.rss``,
                          ``/user/<x>/comments.rss``

What this scraper does NOT handle
---------------------------------
* ``validate``          -> still routed to the JSON-API implementation in
  ``RedditJsonScraper``. Our miners do not call validate(); validation is the
  validator's job and the validator runs PRAW with its own OAuth credentials,
  so the JSON path is fine to keep there.

Schema notes
------------
The Atom feed exposes id/title/url/author/community/body/created_at -- which is
exactly the set of fields ``RedditContent`` requires. Fields like ``score``,
``upvote_ratio``, ``num_comments``, ``over_18`` are not present in the RSS feed
and are left as ``None``/``False``. These are optional in RedditContent and the
upstream PR #839 validator only requires that each sampled row be constructable
as a DataEntity, so missing-but-optional fields do not fail validation.

Parent_id for comments is also unavailable from RSS, so comments coming from
this scraper are emitted with ``parent_id=None``. ``RedditContent`` already
treats parent_id as optional, so this is safe.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import os
import re
import traceback
import urllib.parse
import xml.etree.ElementTree as ET
from html import unescape
from typing import List, Optional

import aiohttp
import bittensor as bt

from common.data import DataEntity
from common.date_range import DateRange
from common.protocol import KeywordMode
from scraping.reddit.model import (
    DELETED_USER,
    RedditContent,
    RedditDataType,
)
from scraping.reddit.reddit_json_scraper import RedditJsonScraper
from scraping.reddit.utils import normalize_label, normalize_permalink
from scraping.scraper import ScrapeConfig


_ATOM_NS = {
    "atom": "http://www.w3.org/2005/Atom",
    "media": "http://search.yahoo.com/mrss/",
}

# Strip raw HTML tags inside <content type="html"> bodies. The RSS feed escapes
# everything once at the XML layer; once etree decodes the entity references we
# still have markup like <p>, <a>, <strong> etc inside. The body field in
# RedditContent is expected to be the post selftext, so we cleanup-strip those
# tags while preserving the textual content.
_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")
_USERNAME_RE = re.compile(r"^/u/(?P<name>[^/]+)/?$")


def _strip_html(value: Optional[str]) -> str:
    if not value:
        return ""
    # double unescape: the entry text itself is already XML-decoded, but the
    # *content* is doubly-encoded (HTML escaped inside the XML-escaped feed),
    # so &amp;lt;p&amp;gt; -> &lt;p&gt; -> <p> after both passes.
    text = unescape(value)
    text = unescape(text)
    text = _TAG_RE.sub(" ", text)
    text = _WS_RE.sub(" ", text)
    return text.strip()


def _parse_rfc3339(value: Optional[str]) -> Optional[dt.datetime]:
    if not value:
        return None
    try:
        # Atom uses RFC3339 with explicit timezone offset.
        # Handle 'Z' suffix and '+00:00' uniformly.
        if value.endswith("Z"):
            value = value[:-1] + "+00:00"
        return dt.datetime.fromisoformat(value).astimezone(dt.timezone.utc)
    except Exception:
        return None


class RedditRssScraper(RedditJsonScraper):
    """Reddit scraper that reads ``.rss`` (Atom) feeds instead of ``.json``.

    Inherits ``validate`` and ``_fetch_content_from_url`` from the JSON scraper
    so validation paths (used by validators, not miners) continue to work.
    """

    BASE_URL = "https://www.reddit.com"

    # Reddit RSS feeds use the same UA shape as the JSON scraper. Some endpoints
    # are stricter about user-agent and reject obvious python/curl signatures.
    USER_AGENT = os.getenv(
        "REDDIT_RSS_USER_AGENT",
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36",
    )

    # Reddit caps each RSS feed at 100 items.
    MAX_RSS_LIMIT = 100

    # ------------------------------------------------------------------ utils

    @classmethod
    def _atom_entries(cls, xml_text: str) -> List[ET.Element]:
        if not xml_text:
            return []
        try:
            root = ET.fromstring(xml_text)
        except ET.ParseError as exc:
            bt.logging.warning(f"RedditRssScraper failed to parse Atom feed: {exc}")
            return []
        # Reddit's Atom feed is always a top-level <feed>.
        return root.findall("atom:entry", _ATOM_NS)

    @staticmethod
    def _first_text(entry: ET.Element, path: str) -> str:
        node = entry.find(path, _ATOM_NS)
        if node is None:
            return ""
        return (node.text or "").strip()

    @staticmethod
    def _first_attr(entry: ET.Element, path: str, attr: str) -> str:
        node = entry.find(path, _ATOM_NS)
        if node is None:
            return ""
        return node.attrib.get(attr, "")

    async def _fetch_rss(
        self, session: aiohttp.ClientSession, url: str
    ) -> List[ET.Element]:
        for attempt in range(self.MAX_RETRIES):
            try:
                async with session.get(
                    url, timeout=self.REQUEST_TIMEOUT
                ) as response:
                    if response.status != 200:
                        if attempt < self.MAX_RETRIES - 1:
                            await asyncio.sleep(self.RETRY_DELAY)
                            continue
                        bt.logging.warning(
                            f"RedditRssScraper got status {response.status} from {url}"
                        )
                        return []
                    text = await response.text()
                    return self._atom_entries(text)
            except asyncio.TimeoutError:
                bt.logging.warning(
                    f"RedditRssScraper timeout fetching {url}, "
                    f"attempt {attempt + 1}/{self.MAX_RETRIES}"
                )
                if attempt < self.MAX_RETRIES - 1:
                    await asyncio.sleep(self.RETRY_DELAY)
                    continue
            except Exception as exc:
                bt.logging.warning(
                    f"RedditRssScraper error fetching {url}: {exc}"
                )
                if attempt < self.MAX_RETRIES - 1:
                    await asyncio.sleep(self.RETRY_DELAY)
                    continue
        return []

    # ------------------------------------------------------------------ parse

    def _parse_atom_entry(
        self, entry: ET.Element, *, default_subreddit: Optional[str] = None
    ) -> Optional[RedditContent]:
        """Convert one Atom <entry> into a RedditContent object.

        Returns None for entries we cannot interpret.
        """
        try:
            eid = self._first_text(entry, "atom:id")
            if not eid:
                return None

            # id looks like ``t3_<post>`` for posts or ``t1_<comment>`` for
            # comments. Anything else (e.g. a search-result id that's just the
            # URL) we treat as a post since search.rss only returns posts.
            if eid.startswith("t1_"):
                data_type = RedditDataType.COMMENT
            elif eid.startswith("t3_"):
                data_type = RedditDataType.POST
            else:
                data_type = RedditDataType.POST

            # Author
            author_name = self._first_text(entry, "atom:author/atom:name")
            match = _USERNAME_RE.match(author_name)
            username = (
                match.group("name") if match else author_name.lstrip("/").lstrip("u/")
            )
            if not username or username == "[deleted]":
                username = DELETED_USER

            # Community (subreddit). RSS exposes it as `<category term="X" label="r/X"/>`.
            label = self._first_attr(entry, "atom:category", "label")
            term = self._first_attr(entry, "atom:category", "term")
            community = label or (f"r/{term}" if term else "")
            if not community and default_subreddit:
                community = (
                    default_subreddit
                    if default_subreddit.startswith("r/")
                    else f"r/{default_subreddit}"
                )

            # Title & body
            title = self._first_text(entry, "atom:title")
            content_html = self._first_text(entry, "atom:content")
            body = _strip_html(content_html)

            # Timestamps
            published = (
                _parse_rfc3339(self._first_text(entry, "atom:published"))
                or _parse_rfc3339(self._first_text(entry, "atom:updated"))
                or dt.datetime.now(dt.timezone.utc)
            )

            # Permalink / URL
            link_href = ""
            for link_el in entry.findall("atom:link", _ATOM_NS):
                rel = link_el.attrib.get("rel", "alternate")
                if rel == "alternate":
                    link_href = link_el.attrib.get("href", "")
                    break
            if not link_href:
                link_href = self._first_attr(entry, "atom:link", "href")

            permalink = link_href
            if permalink.startswith(self.BASE_URL):
                permalink = permalink[len(self.BASE_URL) :]
            url = f"{self.BASE_URL}{normalize_permalink(permalink)}" if permalink else link_href

            content = RedditContent(
                id=eid,
                url=url,
                username=username,
                communityName=community,
                body=body if data_type == RedditDataType.POST else (body or title),
                createdAt=published,
                dataType=data_type,
                title=title if data_type == RedditDataType.POST else None,
                parentId=None,
                media=None,  # RSS feed does not expose canonical media URLs
                is_nsfw=False,
                score=None,
                upvote_ratio=None,
                num_comments=None,
                scrapedAt=dt.datetime.now(dt.timezone.utc),
            )
            return content
        except Exception as exc:
            bt.logging.trace(f"RedditRssScraper failed to parse Atom entry: {exc}")
            return None

    # ----------------------------------------------------------------- scrape

    def _make_session(self, **kwargs) -> aiohttp.ClientSession:  # type: ignore[override]
        # Reuse parent helper but ensure we override the UA to the RSS-specific
        # one (Reddit is pickier about the .rss endpoints in our testing).
        headers = {"User-Agent": self.USER_AGENT}
        try:
            from aiohttp_socks import ProxyConnector  # type: ignore

            if os.getenv("USE_TOR_PROXY", "").lower() == "true":
                connector = ProxyConnector.from_url(self.TOR_PROXY)
                return aiohttp.ClientSession(
                    headers=headers, connector=connector, **kwargs
                )
        except ImportError:
            pass
        return aiohttp.ClientSession(headers=headers, **kwargs)

    async def scrape(self, scrape_config: ScrapeConfig) -> List[DataEntity]:
        """Scrape recent posts (and optionally comments) from a subreddit."""
        assert (
            not scrape_config.labels or len(scrape_config.labels) <= 1
        ), "Can only scrape 1 subreddit at a time."

        subreddit_name = (
            normalize_label(scrape_config.labels[0]) if scrape_config.labels else "all"
        )
        bt.logging.trace(
            f"Running Reddit RSS scraper with subreddit: {subreddit_name}."
        )

        limit = min(scrape_config.entity_limit, self.MAX_RSS_LIMIT)
        sort = self._get_sort_for_date_range(scrape_config.date_range.end)
        # The .rss endpoint mirrors the .json endpoint paths: ``new``, ``hot``,
        # ``top``, ``rising``, ``controversial``.
        sort_path = sort.replace(".json", "")

        contents: List[RedditContent] = []
        try:
            async with self._make_session() as session:
                post_url = (
                    f"{self.BASE_URL}/r/{subreddit_name}/{sort_path}.rss?limit={limit}"
                )
                for entry in await self._fetch_rss(session, post_url):
                    content = self._parse_atom_entry(
                        entry, default_subreddit=subreddit_name
                    )
                    if content:
                        # search.rss returns t3_ ids; new.rss always does too.
                        # If for some reason we got an entry without a `t3_`
                        # id, force POST data_type for new.rss results.
                        if content.data_type != RedditDataType.POST:
                            content.data_type = RedditDataType.POST
                            content.parent_id = None
                        contents.append(content)

                if (
                    os.getenv("REDDIT_SCHEDULED_INCLUDE_COMMENTS", "true").lower()
                    == "true"
                ):
                    comments_url = (
                        f"{self.BASE_URL}/r/{subreddit_name}/comments.rss?limit={limit}"
                    )
                    for entry in await self._fetch_rss(session, comments_url):
                        content = self._parse_atom_entry(
                            entry, default_subreddit=subreddit_name
                        )
                        if not content:
                            continue
                        # comments.rss returns t1_ ids; ensure dataType is set.
                        content.data_type = RedditDataType.COMMENT
                        contents.append(content)
        except Exception:
            bt.logging.error(
                "Failed to scrape reddit (RSS) for "
                f"subreddit {subreddit_name}: {traceback.format_exc()}"
            )
            return []

        min_created_at = dt.datetime.now(dt.timezone.utc) - dt.timedelta(
            hours=int(os.getenv("REDDIT_SCHEDULED_MAX_AGE_HOURS", "24"))
        )
        max_created_at = dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=10)

        skip_media_posts = (
            os.getenv("REDDIT_SCHEDULED_SKIP_MEDIA_POSTS", "true").lower()
            in {"1", "true", "yes", "on"}
        )

        filtered_contents: List[RedditContent] = []
        skipped_media = 0
        for content in contents:
            if (
                content.created_at < min_created_at
                or content.created_at > max_created_at
            ):
                continue
            if skip_media_posts and content.media:
                skipped_media += 1
                continue
            if content.is_nsfw and content.media:
                continue
            filtered_contents.append(content)

        bt.logging.success(
            f"RedditRssScraper completed scrape for subreddit {subreddit_name}. "
            f"Scraped {len(filtered_contents)} items "
            f"(filtered out {len(contents) - len(filtered_contents)} stale/future/media posts; "
            f"scheduled_media_skipped={skipped_media})."
        )

        return [
            RedditContent.to_data_entity(content=content)
            for content in filtered_contents
        ]

    # ---------------------------------------------------------- on-demand OD

    async def on_demand_scrape(
        self,
        usernames: Optional[List[str]] = None,
        subreddit: str = "all",
        keywords: Optional[List[str]] = None,
        keyword_mode: KeywordMode = "all",
        start_datetime: Optional[dt.datetime] = None,
        end_datetime: Optional[dt.datetime] = None,
        limit: int = 100,
    ) -> List[DataEntity]:
        if (
            all(p is None for p in (usernames, keywords, start_datetime, end_datetime))
            and subreddit == "all"
        ):
            bt.logging.trace("All OD search parameters are None, returning empty list")
            return []

        bt.logging.trace(
            "RedditRssScraper OD: "
            f"usernames={usernames}, subreddit={subreddit}, "
            f"keywords={keywords}, mode={keyword_mode}, "
            f"start={start_datetime}, end={end_datetime}, limit={limit}"
        )

        limit = min(int(limit or 100), self.MAX_RSS_LIMIT)
        # Reddit caps each RSS feed at 100. Search and listing pagination via
        # ``after=`` is not supported by the RSS endpoint so we just request
        # the max and filter locally.
        fetch_limit = self.MAX_RSS_LIMIT

        contents: List[RedditContent] = []
        try:
            async with self._make_session() as session:

                # ---- Case 1: users (OR over usernames) ----
                if usernames:
                    for username in usernames[:10]:
                        try:
                            for kind in ("submitted", "comments"):
                                rss_url = (
                                    f"{self.BASE_URL}/user/{username}/{kind}.rss"
                                    f"?limit={fetch_limit}"
                                )
                                entries = await self._fetch_rss(session, rss_url)
                                for entry in entries:
                                    content = self._parse_atom_entry(entry)
                                    if content and self._matches_criteria(
                                        content,
                                        keywords,
                                        keyword_mode,
                                        start_datetime,
                                        end_datetime,
                                    ):
                                        contents.append(content)
                                        if len(contents) >= limit:
                                            break
                                if len(contents) >= limit:
                                    break
                        except Exception as exc:
                            bt.logging.warning(
                                f"RedditRssScraper failed user OD '{username}': {exc}"
                            )
                            continue
                        if len(contents) >= limit:
                            break

                # ---- Case 2: subreddit (+ optional keywords) ----
                else:
                    subreddit_name = (
                        subreddit.removeprefix("r/")
                        if isinstance(subreddit, str) and subreddit.startswith("r/")
                        else (subreddit or "all")
                    )

                    if keywords:
                        if keyword_mode == "all":
                            search_query = " AND ".join(
                                f'"{kw}"' for kw in keywords
                            )
                        else:
                            search_query = " OR ".join(
                                f'"{kw}"' for kw in keywords
                            )

                        # Pick the narrowest `t=` window that still includes the
                        # validator's date range. RSS search has fixed time
                        # buckets only (hour/day/week/month/year/all).
                        t = self._choose_time_window(start_datetime)
                        restrict = "on" if subreddit_name and subreddit_name != "all" else "off"
                        params = {
                            "q": search_query,
                            "sort": "new",
                            "t": t,
                            "limit": fetch_limit,
                            "restrict_sr": restrict,
                        }
                        if restrict == "on":
                            rss_url = (
                                f"{self.BASE_URL}/r/{subreddit_name}/search.rss?"
                                f"{urllib.parse.urlencode(params)}"
                            )
                        else:
                            rss_url = (
                                f"{self.BASE_URL}/search.rss?"
                                f"{urllib.parse.urlencode(params)}"
                            )
                        entries = await self._fetch_rss(session, rss_url)
                        for entry in entries:
                            content = self._parse_atom_entry(
                                entry, default_subreddit=subreddit_name
                            )
                            if content and self._matches_criteria(
                                content,
                                keywords,
                                keyword_mode,
                                start_datetime,
                                end_datetime,
                            ):
                                contents.append(content)
                                if len(contents) >= limit:
                                    break
                    else:
                        # Just list new posts from the target subreddit.
                        rss_url = (
                            f"{self.BASE_URL}/r/{subreddit_name}/new.rss"
                            f"?limit={fetch_limit}"
                        )
                        entries = await self._fetch_rss(session, rss_url)
                        for entry in entries:
                            content = self._parse_atom_entry(
                                entry, default_subreddit=subreddit_name
                            )
                            if content and self._matches_criteria(
                                content,
                                keywords,
                                keyword_mode,
                                start_datetime,
                                end_datetime,
                            ):
                                contents.append(content)
                                if len(contents) >= limit:
                                    break

                        if (
                            len(contents) < limit
                            and os.getenv(
                                "REDDIT_OD_INCLUDE_COMMENTS", "true"
                            ).lower()
                            == "true"
                        ):
                            comments_url = (
                                f"{self.BASE_URL}/r/{subreddit_name}/comments.rss"
                                f"?limit={fetch_limit}"
                            )
                            for entry in await self._fetch_rss(session, comments_url):
                                content = self._parse_atom_entry(
                                    entry, default_subreddit=subreddit_name
                                )
                                if not content:
                                    continue
                                content.data_type = RedditDataType.COMMENT
                                if self._matches_criteria(
                                    content,
                                    keywords,
                                    keyword_mode,
                                    start_datetime,
                                    end_datetime,
                                ):
                                    contents.append(content)
                                    if len(contents) >= limit:
                                        break

        except Exception:
            bt.logging.error(
                f"Reddit RSS OD scrape failed: {traceback.format_exc()}"
            )
            return []

        contents = contents[:limit]
        bt.logging.success(
            f"RedditRssScraper OD scrape completed. Found {len(contents)} items."
        )
        return [
            RedditContent.to_data_entity(content=content) for content in contents
        ]

    @staticmethod
    def _choose_time_window(start_datetime: Optional[dt.datetime]) -> str:
        """Pick the narrowest RSS search time bucket that still includes start_datetime."""
        if start_datetime is None:
            return "week"
        delta = dt.datetime.now(dt.timezone.utc) - start_datetime
        if delta <= dt.timedelta(hours=1):
            return "hour"
        if delta <= dt.timedelta(days=1):
            return "day"
        if delta <= dt.timedelta(days=7):
            return "week"
        if delta <= dt.timedelta(days=31):
            return "month"
        if delta <= dt.timedelta(days=366):
            return "year"
        return "all"
