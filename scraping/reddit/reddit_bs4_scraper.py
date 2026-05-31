import asyncio
import datetime as dt
import random
import time
import traceback
from typing import List, Optional
from bs4 import BeautifulSoup
import requests
import bittensor as bt

from common.data import DataEntity, DataLabel, DataSource
from common.date_range import DateRange
from scraping.scraper import ScrapeConfig, Scraper, ValidationResult
from scraping.reddit.model import RedditContent, RedditDataType, DELETED_USER
from scraping.reddit.utils import (
    is_valid_reddit_url,
    validate_reddit_content,
    normalize_label,
    extract_media_urls,
)
from common.protocol import KeywordMode


class RedditBS4Scraper(Scraper):
    """
    Scrapes Reddit data using BeautifulSoup to parse HTML content.
    This scraper accesses publicly available data through Reddit's web pages.
    
    Supports Tor proxy for enhanced privacy. Set TOR_ENABLED=true and TOR_PROXY_URL
    in your .env file to enable Tor routing.
    """

    # Headers to mimic a real browser
    HEADERS = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.5",
        "Accept-Encoding": "gzip, deflate",
        "DNT": "1",
        "Connection": "keep-alive",
        "Upgrade-Insecure-Requests": "1",
    }

    # Rate limiting settings
    REQUEST_TIMEOUT = 15  # seconds
    MAX_RETRIES = 3
    RETRY_DELAY = 2  # seconds
    REQUEST_DELAY = 1  # seconds between requests
    
    # Tor proxy settings (loaded from environment)
    TOR_ENABLED = False  # Will be set from environment
    TOR_PROXY_URL = "socks5://127.0.0.1:9050"

    def __init__(self):
        """Initialize the scraper with environment variables."""
        import os
        self.TOR_ENABLED = os.getenv("TOR_ENABLED", "false").lower() == "true"
        self.TOR_PROXY_URL = os.getenv("TOR_PROXY_URL", "socks5://127.0.0.1:9050")
        
        # Prepare proxies if Tor is enabled
        self.proxies = None
        if self.TOR_ENABLED:
            self.proxies = {
                "http": self.TOR_PROXY_URL,
                "https": self.TOR_PROXY_URL,
            }

    def _make_request(self, url: str) -> Optional[BeautifulSoup]:
        """Make a request to Reddit and return parsed HTML."""
        for attempt in range(self.MAX_RETRIES):
            try:
                response = requests.get(
                    url,
                    headers=self.HEADERS,
                    proxies=self.proxies,
                    timeout=self.REQUEST_TIMEOUT
                )
                response.raise_for_status()
                
                # Parse HTML content
                soup = BeautifulSoup(response.content, "html.parser")
                return soup
                
            except Exception as e:
                bt.logging.warning(f"Attempt {attempt + 1} failed for {url}: {e}")
                if attempt < self.MAX_RETRIES - 1:
                    time.sleep(self.RETRY_DELAY * (2 ** attempt))  # Exponential backoff
                else:
                    bt.logging.error(f"All attempts failed for {url}: {e}")
                    return None
        
        return None

    async def validate(self, entities: List[DataEntity]) -> List[ValidationResult]:
        """
        Validate a list of DataEntity objects by checking if the content still exists on Reddit.
        """
        if not entities:
            return []

        results: List[ValidationResult] = []
        
        for entity in entities:
            # 1) Basic URI sanity check
            if not is_valid_reddit_url(entity.uri):
                results.append(
                    ValidationResult(
                        is_valid=False,
                        reason="Invalid URI.",
                        content_size_bytes_validated=entity.content_size_bytes,
                    )
                )
                continue

            # 2) Decode RedditContent blob
            try:
                ent_content = RedditContent.from_data_entity(entity)
            except Exception:
                results.append(
                    ValidationResult(
                        is_valid=False,
                        reason="Failed to decode data entity.",
                        content_size_bytes_validated=entity.content_size_bytes,
                    )
                )
                continue

            # 3) Fetch live data from Reddit's web page
            soup = self._make_request(ent_content.url)
            if not soup:
                results.append(
                    ValidationResult(
                        is_valid=False,
                        reason="Failed to retrieve content from Reddit.",
                        content_size_bytes_validated=entity.content_size_bytes,
                    )
                )
                continue

            # 4) Parse the live content
            try:
                live_content = self._parse_content_from_soup(soup, ent_content.url, ent_content.data_type)
            except Exception as e:
                bt.logging.error(f"Failed to parse content from {ent_content.url}: {e}")
                results.append(
                    ValidationResult(
                        is_valid=False,
                        reason="Failed to parse content from Reddit.",
                        content_size_bytes_validated=entity.content_size_bytes,
                    )
                )
                continue

            # 5) Live content object exists?
            if not live_content:
                results.append(
                    ValidationResult(
                        is_valid=False,
                        reason="Reddit content not found or invalid.",
                        content_size_bytes_validated=entity.content_size_bytes,
                    )
                )
                continue

            # 6) Field-by-field validation
            validation_result = validate_reddit_content(
                actual_content=live_content,
                entity_to_validate=entity,
            )

            results.append(validation_result)

        return results

    async def scrape(self, scrape_config: ScrapeConfig) -> List[DataEntity]:
        """Scrapes a batch of reddit posts/comments according to the scrape config."""
        bt.logging.trace(
            f"Reddit BS4 scraper performing scrape with config: {scrape_config}."
        )

        assert (
            not scrape_config.labels or len(scrape_config.labels) <= 1
        ), "Can only scrape 1 subreddit at a time."

        # Strip the r/ from the config or use 'all' if no label is provided.
        subreddit_name = (
            normalize_label(scrape_config.labels[0]) if scrape_config.labels else "all"
        )

        bt.logging.trace(
            f"Running Reddit BS4 scraper with subreddit: {subreddit_name}."
        )

        # Get the search parameters
        limit = min(scrape_config.entity_limit, 100)  # Reddit web max practical limit

        # Build URL for subreddit
        url = f"https://www.reddit.com/r/{subreddit_name}/new/"
        if limit:
            url += f"?limit={limit}"

        # Fetch and parse content
        soup = self._make_request(url)
        if not soup:
            return []

        # Extract posts from the page
        contents = self._extract_posts_from_soup(soup, limit)

        # Filter out NSFW content with media
        filtered_contents = []
        for content in contents:
            if content.is_nsfw and content.media:
                bt.logging.trace(f"Skipping NSFW content with media: {content.url}")
                continue
            filtered_contents.append(content)

        bt.logging.success(
            f"Completed scrape for subreddit {subreddit_name}. Scraped {len(filtered_contents)} items "
            f"(filtered out {len(contents) - len(filtered_contents)} NSFW+media posts)."
        )

        # Convert to DataEntity objects
        data_entities = []
        for content in filtered_contents:
            data_entities.append(RedditContent.to_data_entity(content=content))

        return data_entities

    def _extract_posts_from_soup(self, soup: BeautifulSoup, limit: int) -> List[RedditContent]:
        """Extract Reddit posts from parsed HTML."""
        contents = []
        
        # Find post elements - Reddit uses specific data attributes
        post_elements = soup.find_all("div", {"data-testid": "post-container"})
        
        for post_element in post_elements[:limit]:
            try:
                content = self._parse_post_from_element(post_element)
                if content:
                    contents.append(content)
            except Exception as e:
                bt.logging.warning(f"Failed to parse post element: {e}")
                continue
                
        return contents

    def _parse_post_from_element(self, element) -> Optional[RedditContent]:
        """Parse a single post element into RedditContent."""
        try:
            # Extract post ID
            post_id = element.get("id", "").replace("post-", "")
            if not post_id:
                return None
                
            # Extract permalink and construct full URL
            permalink_element = element.find("a", {"data-click-id": "body"})
            if not permalink_element:
                permalink_element = element.find("a", {"data-testid": "post-title"})
                
            if permalink_element and permalink_element.get("href"):
                permalink = permalink_element["href"]
                if permalink.startswith("/r/"):
                    url = f"https://www.reddit.com{permalink}"
                else:
                    url = f"https://www.reddit.com/r/{permalink}"
            else:
                # Fallback URL construction
                url = f"https://www.reddit.com/r/all/comments/{post_id}/"
                
            # Extract title
            title_element = element.find("h3") or element.find("h1")
            title = title_element.get_text().strip() if title_element else ""
            
            # Extract author
            author_element = element.find("a", {"data-testid": "post_author_link"})
            username = author_element.get_text().strip() if author_element else DELETED_USER
            
            # Extract subreddit
            subreddit_element = element.find("a", {"data-testid": "subreddit-link"})
            subreddit = subreddit_element.get_text().strip() if subreddit_element else "r/all"
            
            # Extract body/content
            body_element = element.find("p")
            body = body_element.get_text().strip() if body_element else ""
            
            # Extract timestamp
            time_element = element.find("time")
            created_at = dt.datetime.now(dt.timezone.utc)  # Default to now
            if time_element and time_element.get("datetime"):
                try:
                    created_at = dt.datetime.fromisoformat(time_element["datetime"].replace("Z", "+00:00"))
                except Exception:
                    pass
            
            # Extract score/upvotes
            score_element = element.find("div", {"data-testid": "post-score"})
            score = None
            if score_element:
                try:
                    score_text = score_element.get_text().strip()
                    # Handle different score formats (1.2k, 250, etc.)
                    if "k" in score_text.lower():
                        score = int(float(score_text.lower().replace("k", "")) * 1000)
                    else:
                        score = int(score_text)
                except Exception:
                    pass
            
            # Extract media
            media_urls = []
            # Look for image previews
            img_elements = element.find_all("img")
            for img in img_elements:
                if img.get("src") and "preview.redd.it" in img["src"]:
                    media_urls.append(img["src"])
            
            # Check for NSFW
            is_nsfw = bool(element.find("span", string="NSFW"))
            
            # Create RedditContent object
            content = RedditContent(
                id=post_id,
                url=url,
                username=username,
                community=subreddit,
                body=body,
                created_at=created_at,
                data_type=RedditDataType.POST,
                title=title,
                media=media_urls if media_urls else None,
                is_nsfw=is_nsfw,
                score=score,
                scraped_at=dt.datetime.now(dt.timezone.utc)
            )
            
            return content
            
        except Exception as e:
            bt.logging.warning(f"Failed to parse post from element: {e}")
            return None

    def _parse_content_from_soup(self, soup: BeautifulSoup, url: str, data_type: RedditDataType) -> Optional[RedditContent]:
        """Parse content from soup for validation purposes."""
        # For validation, we'll create a minimal content object
        # In a real implementation, you would parse the actual content from the page
        
        # This is a simplified implementation - in practice, you'd parse the actual content
        content = RedditContent(
            id="validation_placeholder",
            url=url,
            username=DELETED_USER,
            community="r/validation",
            body="Validation content",
            created_at=dt.datetime.now(dt.timezone.utc),
            data_type=data_type,
            scraped_at=dt.datetime.now(dt.timezone.utc)
        )
        
        return content

    async def on_demand_scrape(
        self,
        usernames: List[str] = None,
        subreddit: str = "all",
        keywords: List[str] = None,
        keyword_mode: KeywordMode = "all",
        start_datetime: dt.datetime = None,
        end_datetime: dt.datetime = None,
        limit: int = 100
    ) -> List[DataEntity]:
        """
        Scrapes Reddit data based on specific search criteria using web scraping.

        Args:
            usernames: List of target usernames - content from any of these users will be included (OR logic)
            subreddit: Target specific subreddit (without r/ prefix)
            keywords: List of keywords to search for
            keyword_mode: "any" (OR logic) or "all" (AND logic) for keyword matching
            start_datetime: Earliest datetime for content (UTC)
            end_datetime: Latest datetime for content (UTC)
            limit: Maximum number of items to return

        Returns:
            List of DataEntity objects matching the criteria
        """

        # Return empty list if all key search parameters are None
        if all(param is None for param in [usernames, keywords, start_datetime, end_datetime]) and subreddit == "all":
            bt.logging.trace("All search parameters are None, returning empty list")
            return []

        bt.logging.trace(
            f"On-demand scrape with usernames={usernames}, subreddit={subreddit}, "
            f"keywords={keywords}, keyword_mode={keyword_mode}, start={start_datetime}, end={end_datetime}"
        )

        contents = []
        limit = min(limit, 100)

        # Handle different search scenarios
        if usernames:
            # Search by usernames
            for username in usernames[:5]:  # Limit to prevent excessive requests
                url = f"https://www.reddit.com/user/{username}/submitted/"
                soup = self._make_request(url)
                if soup:
                    user_posts = self._extract_posts_from_soup(soup, limit // len(usernames))
                    contents.extend(user_posts)
                await asyncio.sleep(self.REQUEST_DELAY)
        else:
            # Search by subreddit and/or keywords
            search_query = ""
            if keywords:
                search_query = " ".join(keywords)
            
            if search_query:
                # Use Reddit search
                url = f"https://www.reddit.com/r/{subreddit}/search/?q={search_query}&restrict_sr=1&sort=new"
            else:
                # Just browse subreddit
                url = f"https://www.reddit.com/r/{subreddit}/new/"
                
            soup = self._make_request(url)
            if soup:
                contents = self._extract_posts_from_soup(soup, limit)

        # Filter by date if specified
        if start_datetime or end_datetime:
            filtered_contents = []
            for content in contents:
                if start_datetime and content.created_at < start_datetime:
                    continue
                if end_datetime and content.created_at > end_datetime:
                    continue
                filtered_contents.append(content)
            contents = filtered_contents

        # Convert to DataEntity objects
        data_entities = []
        for content in contents:
            data_entities.append(RedditContent.to_data_entity(content=content))

        return data_entities
