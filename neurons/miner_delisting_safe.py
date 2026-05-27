import asyncio
import datetime as dt
import sys
import time
import traceback
import typing

import bittensor as bt

from common import constants, utils
from common.data import DataSource
from common.protocol import OnDemandRequest
from neurons.miner import Miner
from scraping.reddit.reddit_json_scraper import RedditJsonScraper
from scraping.x.apidojo_scraper import ApiDojoTwitterScraper


class DelistingSafeMiner(Miner):
    """Targeted hotfix wrapper for validator-facing on-demand reliability."""

    ON_DEMAND_CONCURRENCY = 2
    ON_DEMAND_MIN_SECONDS_REMAINING = 30
    ON_DEMAND_SCRAPE_TIMEOUT_SECONDS = 75

    def __init__(self, config=None):
        super().__init__(config=config)
        self.on_demand_semaphore = asyncio.Semaphore(self.ON_DEMAND_CONCURRENCY)
        self.on_demand_tasks: set[asyncio.Task] = set()

        if not self.config.offline:
            bt.logging.info("Attaching OnDemandRequest forward function to miner axon.")
            self.axon.attach(
                forward_fn=self.loop_poll_on_demand_active_jobs,
                blacklist_fn=self.get_on_demand_blacklist,
                priority_fn=self.get_on_demand_priority,
            )

    async def get_on_demand_blacklist(
        self, synapse: OnDemandRequest
    ) -> typing.Tuple[bool, str]:
        return self.default_blacklist(synapse)

    async def get_on_demand_priority(self, synapse: OnDemandRequest) -> float:
        return self.default_priority(synapse)

    async def process_on_demand_jobs_queue(self):
        while not self.should_exit:
            try:
                job_request = await asyncio.wait_for(
                    self.on_demand_job_queue.get(), timeout=20.0
                )
            except asyncio.TimeoutError:
                continue
            except Exception:
                bt.logging.exception("Failed to get item from on_demand_job_queue")
                continue

            try:
                seconds_remaining = (
                    job_request.expire_at - dt.datetime.now(dt.timezone.utc)
                ).total_seconds()
                if seconds_remaining < self.ON_DEMAND_MIN_SECONDS_REMAINING:
                    bt.logging.warning(
                        f"Skipping expired/near-expired on-demand job {job_request.id}: "
                        f"{seconds_remaining:.1f}s remaining, need "
                        f"{self.ON_DEMAND_MIN_SECONDS_REMAINING}s"
                    )
                    continue

                task = asyncio.create_task(self.scrape_on_demand_job(job_request))
                self.on_demand_tasks.add(task)
                task.add_done_callback(self.on_demand_tasks.discard)
            except Exception:
                bt.logging.exception("Failed to schedule item from on_demand_job_queue")

    async def scrape_on_demand_job(self, job_request):
        async with self.on_demand_semaphore:
            return await super().scrape_on_demand_job(job_request)

    async def loop_poll_on_demand_active_jobs(
        self, synapse: OnDemandRequest, reraise_instead_of_return_empty: bool = False
    ) -> OnDemandRequest:
        """Handle on-demand requests with bounded time and consistent fallbacks."""
        synapse.version = constants.PROTOCOL_VERSION
        synapse.data = []
        hotkey = getattr(getattr(synapse, "dendrite", None), "hotkey", "internal")

        if synapse.source not in (DataSource.X, DataSource.REDDIT):
            bt.logging.warning(
                f"Rejecting on-demand request from {hotkey}: unsupported source {synapse.source}"
            )
            return synapse

        try:
            start_dt = (
                utils.parse_iso_date(synapse.start_date)
                if synapse.start_date
                else dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=1)
            )
            end_dt = (
                utils.parse_iso_date(synapse.end_date)
                if synapse.end_date
                else dt.datetime.now(dt.timezone.utc)
            )

            if start_dt is None:
                start_dt = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=1)
            if end_dt is None:
                end_dt = dt.datetime.now(dt.timezone.utc)
            if start_dt.tzinfo is None:
                start_dt = start_dt.replace(tzinfo=dt.timezone.utc)
            if end_dt.tzinfo is None:
                end_dt = end_dt.replace(tzinfo=dt.timezone.utc)

            limit = max(1, min(int(synapse.limit or 100), 100))
            bt.logging.info(
                f"On-demand request from {hotkey}: source={synapse.source}, "
                f"limit={limit}, usernames={len(synapse.usernames)}, "
                f"keywords={len(synapse.keywords)}, has_url={bool(synapse.url)}, "
                f"range={start_dt.isoformat()}..{end_dt.isoformat()}"
            )

            if synapse.source == DataSource.X:
                scraper = ApiDojoTwitterScraper()
                scrape_coro = scraper.on_demand_scrape(
                    usernames=synapse.usernames,
                    keywords=synapse.keywords,
                    url=synapse.url,
                    keyword_mode=synapse.keyword_mode,
                    start_datetime=start_dt,
                    end_datetime=end_dt,
                    limit=limit,
                )
            else:
                scraper = RedditJsonScraper()
                scrape_coro = scraper.on_demand_scrape(
                    usernames=synapse.usernames,
                    subreddit=synapse.keywords[0] if synapse.keywords else "all",
                    keywords=synapse.keywords[1:] if len(synapse.keywords) > 1 else None,
                    keyword_mode=synapse.keyword_mode,
                    start_datetime=start_dt,
                    end_datetime=end_dt,
                    limit=limit,
                )

            data_entities = await asyncio.wait_for(
                scrape_coro, timeout=self.ON_DEMAND_SCRAPE_TIMEOUT_SECONDS
            )
            synapse.data = data_entities[:limit]
            bt.logging.success(
                f"Returning {len(synapse.data)} on-demand items to {hotkey}"
            )
        except asyncio.TimeoutError:
            bt.logging.warning(
                f"Timed out on-demand request from {hotkey} after "
                f"{self.ON_DEMAND_SCRAPE_TIMEOUT_SECONDS}s; returning empty response"
            )
            if reraise_instead_of_return_empty:
                raise
        except Exception as e:
            bt.logging.error(f"Error in on-demand request from {hotkey}: {e}")
            bt.logging.debug(traceback.format_exc())
            if reraise_instead_of_return_empty:
                raise

        return synapse


if __name__ == "__main__":
    with DelistingSafeMiner() as miner:
        while True:
            time.sleep(60)
