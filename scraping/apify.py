import asyncio
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from decimal import Decimal
from typing import List, Optional, Tuple

from apify_client import ApifyClientAsync
import bittensor as bt
from pydantic import BaseModel, Field, PositiveInt

from dotenv import load_dotenv

from common.data import StrictBaseModel

load_dotenv()


# Default Apify monthly budget (USD). Free plan = $5/mo. Override via the
# APIFY_MONTHLY_BUDGET_USD env var (e.g. APIFY_MONTHLY_BUDGET_USD=49 for the
# Starter plan, or APIFY_MONTHLY_BUDGET_USD=0 to effectively disable Apify).
DEFAULT_APIFY_BUDGET_USD = 5.0

# Cache window for Apify usage queries. Apify's /usage/monthly endpoint is
# cheap but we don't want to hammer it on every actor run; 5 min strikes a
# reasonable balance between accuracy and API friendliness.
USAGE_CACHE_TTL_SECS = 300

# Headroom: stop new actor runs slightly BEFORE the hard limit so we don't
# accidentally tip over due to in-flight usage that hasn't been billed yet.
DEFAULT_BUDGET_HEADROOM_USD = 0.10

# Per-run hard cap (Apify aborts the run if charges exceed this). Picked at
# ~50x the typical apidojo 5-tweet run cost so individual runs have plenty of
# headroom while a single runaway run can't burn through the monthly budget.
# Some pay-per-event actors (e.g. apidojo/tweet-scraper after its 2026
# migration) ship a default of $0.002 which is too small to even start the
# actor and causes every run to abort with status='ABORTED' — so we override
# the actor's default with a value that comfortably covers a normal run.
DEFAULT_PER_RUN_CHARGE_CAP_USD = 0.10


class RunConfig(StrictBaseModel):
    """Configuration parameters for a single Apify Actor run."""

    api_key: str = Field(
        description="The Apify API token.",
        default=os.getenv("APIFY_API_TOKEN"),
        min_length=1,  # Can't be empty.
    )

    actor_id: str = Field(
        description="The ID of the actor to run.",
        min_length=1,  # Can't be empty.
    )

    timeout_secs: PositiveInt = Field(
        description="The timeout for the actor run.",
        default=180,
    )

    max_data_entities: PositiveInt = Field(
        description="The maximum number of items to be returned by the actor. The client will not be charged for more items than this value.",
        default=100,
    )

    debug_info: str = Field(
        description="Optional debug info to include in logs relating to this run."
    )

    memory_mb: Optional[int] = Field(
        description="The amount of memory in mb to use for this run.", default=None
    )

    max_total_charge_usd: Optional[float] = Field(
        description=(
            "Per-run hard cap on Apify charges in USD. Apify aborts the run "
            "automatically when this is hit. Some pay-per-event actors (e.g. "
            "apidojo/tweet-scraper after its 2026 migration) ship a default of "
            "$0.002, which is too small to even start the actor and causes "
            "every run to abort with status='ABORTED'. Set this to a value that "
            "comfortably covers a single run's expected cost (e.g. ~$0.10 for "
            "a 5-tweet apidojo scrape)."
        ),
        default=DEFAULT_PER_RUN_CHARGE_CAP_USD,
    )


class ActorRunError(Exception):
    """Exception raised when an actor run fails."""

    def __init__(self, message: str):
        self.message = message
        super().__init__(self.message)


class ApifyBudgetExceeded(ActorRunError):
    """Raised when the configured Apify monthly budget has been exhausted.

    Subclasses ActorRunError so existing scraper-side error handling treats
    it as a normal Apify failure (logged + skipped this cycle), preserving
    the rest of the miner's scraping pipeline.
    """

    def __init__(self, used_usd: float, budget_usd: float):
        self.used_usd = used_usd
        self.budget_usd = budget_usd
        super().__init__(
            f"Apify monthly budget exceeded: ${used_usd:.4f} used / ${budget_usd:.2f} budget. "
            f"Increase APIFY_MONTHLY_BUDGET_USD or wait for the next monthly cycle to reset."
        )


def _load_budget_settings() -> Tuple[float, float, bool]:
    """Read budget config from env. Returns (budget_usd, headroom_usd, disabled)."""
    raw_budget = os.getenv("APIFY_MONTHLY_BUDGET_USD", "").strip()
    try:
        budget = float(raw_budget) if raw_budget else DEFAULT_APIFY_BUDGET_USD
    except ValueError:
        bt.logging.warning(
            f"APIFY_MONTHLY_BUDGET_USD={raw_budget!r} is not a number; "
            f"falling back to ${DEFAULT_APIFY_BUDGET_USD:.2f}/mo."
        )
        budget = DEFAULT_APIFY_BUDGET_USD

    raw_headroom = os.getenv("APIFY_BUDGET_HEADROOM_USD", "").strip()
    try:
        headroom = (
            float(raw_headroom) if raw_headroom else DEFAULT_BUDGET_HEADROOM_USD
        )
    except ValueError:
        headroom = DEFAULT_BUDGET_HEADROOM_USD

    disabled = os.getenv("APIFY_BUDGET_CHECK_DISABLED", "").strip().lower() in (
        "1",
        "true",
        "yes",
    )
    return budget, headroom, disabled


class ApifyBudgetGuard:
    """Caches Apify monthly-usage queries and decides whether new runs are allowed.

    Usage:
        guard = ApifyBudgetGuard(api_token=...)
        await guard.check_budget_or_raise()  # raises ApifyBudgetExceeded if over
        await guard.get_usage_usd()          # returns float (cached)
    """

    def __init__(
        self,
        api_token: Optional[str] = None,
        budget_usd: Optional[float] = None,
        headroom_usd: Optional[float] = None,
        cache_ttl_secs: int = USAGE_CACHE_TTL_SECS,
    ):
        self.api_token = api_token or os.getenv("APIFY_API_TOKEN", "")
        env_budget, env_headroom, env_disabled = _load_budget_settings()
        self.budget_usd = budget_usd if budget_usd is not None else env_budget
        self.headroom_usd = (
            headroom_usd if headroom_usd is not None else env_headroom
        )
        self.disabled = env_disabled
        self.cache_ttl_secs = cache_ttl_secs

        self._cached_usage: Optional[float] = None
        self._cached_at: float = 0.0
        self._cache_lock = asyncio.Lock()

    @property
    def effective_budget_usd(self) -> float:
        """Budget minus headroom — the actual cap we enforce."""
        return max(0.0, self.budget_usd - self.headroom_usd)

    async def get_usage_usd(self, force_refresh: bool = False) -> Optional[float]:
        """Fetch monthly Apify usage in USD. Cached for cache_ttl_secs.

        Returns None if the API call fails (network, auth, etc.). Callers should
        treat None as "unknown" — typically allowing the run (fail-open) so a
        transient Apify outage doesn't kill all scraping.
        """
        if not self.api_token:
            return None

        now = time.monotonic()
        async with self._cache_lock:
            if (
                not force_refresh
                and self._cached_usage is not None
                and (now - self._cached_at) < self.cache_ttl_secs
            ):
                return self._cached_usage

            usage = await asyncio.to_thread(_fetch_apify_monthly_usage, self.api_token)
            if usage is not None:
                self._cached_usage = usage
                self._cached_at = now
            return usage

    async def check_budget_or_raise(self, debug_info: str = "") -> None:
        """Raise ApifyBudgetExceeded if usage already meets/exceeds the budget."""
        if self.disabled:
            return

        usage = await self.get_usage_usd()
        if usage is None:
            # Fail open: an Apify API hiccup shouldn't take the whole miner down.
            bt.logging.trace(
                "ApifyBudgetGuard: usage lookup unavailable, allowing run "
                f"{debug_info!r} (fail-open)."
            )
            return

        cap = self.effective_budget_usd
        if usage >= cap:
            bt.logging.warning(
                f"ApifyBudgetGuard: BLOCKING actor run {debug_info!r}. "
                f"Used ${usage:.4f} of ${self.budget_usd:.2f} budget "
                f"(cap with headroom: ${cap:.4f})."
            )
            raise ApifyBudgetExceeded(usage, self.budget_usd)

        # Soft warning at 80%.
        if usage >= 0.80 * cap:
            bt.logging.info(
                f"ApifyBudgetGuard: ${usage:.4f} of ${self.budget_usd:.2f} budget "
                f"used ({100 * usage / cap:.1f}% of cap). "
                "Consider lowering scrape cadence to stay within free tier."
            )


def _fetch_apify_monthly_usage(api_token: str) -> Optional[float]:
    """Synchronous helper — fetch monthly usage USD from Apify's public API.

    Hits ``/v2/users/me/limits``. That endpoint returns:
        data.current.monthlyUsageUsd          (float, USD used this cycle)
        data.monthlyUsageCycle.{startAt,endAt}
        data.limits.maxMonthlyUsageUsd        (float, plan cap)

    Uses urllib (stdlib only) so we don't add an extra HTTP dep. Run inside
    asyncio.to_thread to keep the calling code async-friendly.
    """
    if not api_token:
        return None
    url = (
        "https://api.apify.com/v2/users/me/limits"
        f"?token={urllib.parse.quote(api_token, safe='')}"
    )
    try:
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "sn13-miner-budget-guard/1.0"},
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError) as e:
        bt.logging.trace(f"ApifyBudgetGuard: usage fetch failed ({e}).")
        return None
    except json.JSONDecodeError:
        bt.logging.trace("ApifyBudgetGuard: usage response was not JSON.")
        return None

    try:
        return float(payload["data"]["current"]["monthlyUsageUsd"])
    except (KeyError, TypeError, ValueError):
        bt.logging.trace(
            f"ApifyBudgetGuard: unexpected usage payload shape: {payload!r}"
        )
        return None


# Process-wide singleton — scrapers create ActorRunner() instances liberally
# (often as default args), so we want a shared cache to avoid each one polling
# Apify independently. Lazily constructed so test code can inject a custom one.
_DEFAULT_GUARD: Optional[ApifyBudgetGuard] = None


def get_default_budget_guard() -> ApifyBudgetGuard:
    global _DEFAULT_GUARD
    if _DEFAULT_GUARD is None:
        _DEFAULT_GUARD = ApifyBudgetGuard()
    return _DEFAULT_GUARD


class ActorRunner:
    def __init__(self, budget_guard: Optional[ApifyBudgetGuard] = None):
        # Fall back to the process-wide guard so the cache is shared across
        # all scrapers that instantiate their own ActorRunner.
        self.budget_guard = budget_guard or get_default_budget_guard()

    async def run(self, config: RunConfig, run_input: dict) -> List[dict]:
        """
        Run an Apify actor and return the json results.

        Args:
            config (ActorConfig): The configuration to use for running the actor.
            run_input (dict): The input parameters for the actor run.

        Raises:
            ApifyBudgetExceeded: If the configured monthly Apify budget has been
                hit. Subclass of ActorRunError so existing scraper error handling
                catches it and falls through to "log warning + return [] this cycle".
            ActorRunError: If the actor run fails, raises an exception, with the
                run details in the exception message.

        Returns:
            list[dict]: List of items fetched from the dataset.
        """

        await self.budget_guard.check_budget_or_raise(config.debug_info)

        client = ApifyClientAsync(config.api_key)

        # apify-client expects a Decimal for max_total_charge_usd; convert
        # from float via str() to avoid the float-binary-repr quirks.
        max_charge_usd: Optional[Decimal] = (
            Decimal(str(config.max_total_charge_usd))
            if config.max_total_charge_usd is not None
            else None
        )

        run = await client.actor(config.actor_id).call(
            run_input=run_input,
            max_items=config.max_data_entities,
            max_total_charge_usd=max_charge_usd,
            timeout_secs=config.timeout_secs,
            # If not set, the client will wait indefinitely for the run to finish. Ensure we don't wait forever.
            wait_secs=config.timeout_secs + 5,
            memory_mbytes=config.memory_mb,
        )

        # We want a success status. Timeout is also okay because it will return partial results.
        if "status" not in run or not (
            run["status"].casefold() == "SUCCEEDED".casefold()
            or run["status"].casefold() == "TIMED-OUT".casefold()
        ):
            raise ActorRunError(
                f"Actor ({config.actor_id}) [{config.debug_info}] failed: {run}"
            )
        iterator = client.dataset(run["defaultDatasetId"]).iterate_items()
        items = [i async for i in iterator]

        return items
