import os
import threading
from typing import Callable, Dict
from common.data import DataSource
from scraping.reddit.reddit_custom_scraper import RedditCustomScraper
from scraping.reddit.reddit_json_scraper import RedditJsonScraper
from scraping.reddit.reddit_mc_scraper import RedditMCScraper
from scraping.reddit.reddit_bs4_scraper import RedditBS4Scraper
from scraping.scraper import Scraper, ScraperId


def _get_default_factories():
    """Get default scraper factories, conditionally including X scrapers based on APIFY_API_TOKEN."""
    factories = {
        ScraperId.REDDIT_CUSTOM: RedditCustomScraper,
        ScraperId.REDDIT_JSON: RedditJsonScraper,
        ScraperId.REDDIT_MC: RedditMCScraper,
        ScraperId.REDDIT_BS4: RedditBS4Scraper,
    }
    
    # Only include X/Twitter scrapers if APIFY_API_TOKEN is set
    apify_token = os.getenv("APIFY_API_TOKEN", "").strip()
    if apify_token:
        from scraping.x.microworlds_scraper import MicroworldsTwitterScraper
        from scraping.x.apidojo_scraper import ApiDojoTwitterScraper
        from scraping.x.quacker_url_scraper import QuackerUrlScraper
        
        factories[ScraperId.X_FLASH] = MicroworldsTwitterScraper
        factories[ScraperId.X_MICROWORLDS] = MicroworldsTwitterScraper
        factories[ScraperId.X_APIDOJO] = ApiDojoTwitterScraper
        factories[ScraperId.X_QUACKER] = QuackerUrlScraper
    else:
        import bittensor as bt
        bt.logging.info("APIFY_API_TOKEN not set. X/Twitter scrapers will not be loaded. Running in Reddit-only mode.")
    
    return factories


# For backward compatibility, but will be lazily evaluated
DEFAULT_FACTORIES = _get_default_factories()


class ScraperProvider:
    """A scraper provider will provide the correct scraper based on the source to be scraped."""

    def __init__(
        self, factories: Dict[DataSource, Callable[[], Scraper]] = DEFAULT_FACTORIES
    ):
        self.factories = factories

    def get(self, scraper_id: ScraperId) -> Scraper:
        """Returns a scraper for the given scraper id."""

        assert scraper_id in self.factories, f"Scraper id {scraper_id} not supported."

        return self.factories[scraper_id]()
