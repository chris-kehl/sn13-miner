"""Unit tests for the Apify monthly-budget watchdog (scraping.apify)."""
import asyncio
import os
import time
import unittest
from unittest import mock

from scraping.apify import (
    ApifyBudgetExceeded,
    ApifyBudgetGuard,
    ActorRunError,
    DEFAULT_APIFY_BUDGET_USD,
    _load_budget_settings,
    _fetch_apify_monthly_usage,
    get_default_budget_guard,
)


class TestLoadBudgetSettings(unittest.TestCase):
    """_load_budget_settings parses env vars and falls back to defaults."""

    def setUp(self):
        # Snapshot env so we can isolate test mutations.
        self._snapshot = {
            k: os.environ.get(k)
            for k in (
                "APIFY_MONTHLY_BUDGET_USD",
                "APIFY_BUDGET_HEADROOM_USD",
                "APIFY_BUDGET_CHECK_DISABLED",
            )
        }

    def tearDown(self):
        for k, v in self._snapshot.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def test_defaults_when_unset(self):
        for k in self._snapshot:
            os.environ.pop(k, None)
        budget, headroom, disabled = _load_budget_settings()
        self.assertEqual(budget, DEFAULT_APIFY_BUDGET_USD)
        self.assertGreater(headroom, 0.0)
        self.assertFalse(disabled)

    def test_explicit_budget(self):
        os.environ["APIFY_MONTHLY_BUDGET_USD"] = "32"
        os.environ["APIFY_BUDGET_HEADROOM_USD"] = "0.50"
        budget, headroom, _ = _load_budget_settings()
        self.assertEqual(budget, 32.0)
        self.assertEqual(headroom, 0.5)

    def test_invalid_budget_falls_back(self):
        os.environ["APIFY_MONTHLY_BUDGET_USD"] = "not-a-number"
        budget, _, _ = _load_budget_settings()
        self.assertEqual(budget, DEFAULT_APIFY_BUDGET_USD)

    def test_disabled_flag_recognized(self):
        for v in ("1", "true", "yes", "TRUE"):
            os.environ["APIFY_BUDGET_CHECK_DISABLED"] = v
            _, _, disabled = _load_budget_settings()
            self.assertTrue(disabled, f"value {v!r} should disable")
        os.environ["APIFY_BUDGET_CHECK_DISABLED"] = "false"
        _, _, disabled = _load_budget_settings()
        self.assertFalse(disabled)


class TestApifyBudgetGuard(unittest.IsolatedAsyncioTestCase):
    """ApifyBudgetGuard enforces the configured cap."""

    def _guard(self, budget=10.0, headroom=0.0, token="dummy"):
        return ApifyBudgetGuard(api_token=token, budget_usd=budget, headroom_usd=headroom)

    def test_effective_budget_subtracts_headroom(self):
        g = self._guard(budget=10.0, headroom=0.50)
        self.assertEqual(g.effective_budget_usd, 9.50)

    def test_effective_budget_floors_at_zero(self):
        g = self._guard(budget=0.05, headroom=0.10)
        self.assertEqual(g.effective_budget_usd, 0.0)

    async def test_below_cap_does_not_raise(self):
        g = self._guard(budget=10.0)
        g._cached_usage = 5.0
        g._cached_at = time.monotonic()
        await g.check_budget_or_raise()  # should not raise

    async def test_at_cap_raises(self):
        g = self._guard(budget=10.0)
        g._cached_usage = 10.0
        g._cached_at = time.monotonic()
        with self.assertRaises(ApifyBudgetExceeded):
            await g.check_budget_or_raise()

    async def test_over_cap_raises_with_details(self):
        g = self._guard(budget=10.0)
        g._cached_usage = 12.34
        g._cached_at = time.monotonic()
        try:
            await g.check_budget_or_raise(debug_info="job-x")
            self.fail("expected ApifyBudgetExceeded")
        except ApifyBudgetExceeded as e:
            self.assertEqual(e.used_usd, 12.34)
            self.assertEqual(e.budget_usd, 10.0)
            self.assertIsInstance(e, ActorRunError)

    async def test_disabled_flag_bypasses_check(self):
        g = self._guard(budget=10.0)
        g.disabled = True
        # Even a way-over-cap cached value should NOT raise when disabled.
        g._cached_usage = 1000.0
        g._cached_at = time.monotonic()
        await g.check_budget_or_raise()

    async def test_unknown_usage_is_fail_open(self):
        """If Apify usage lookup returns None, allow the run (don't kill miner)."""
        g = self._guard(budget=10.0, token="")  # empty token => returns None
        # Force fresh lookup; with empty token the helper returns None.
        await g.check_budget_or_raise()  # should NOT raise

    async def test_cache_avoids_repeated_lookups(self):
        """get_usage_usd should not call _fetch_apify_monthly_usage twice within TTL."""
        g = self._guard(budget=10.0, token="abc")
        with mock.patch(
            "scraping.apify._fetch_apify_monthly_usage", return_value=4.0
        ) as mocked:
            v1 = await g.get_usage_usd()
            v2 = await g.get_usage_usd()
            self.assertEqual(v1, 4.0)
            self.assertEqual(v2, 4.0)
            self.assertEqual(mocked.call_count, 1, "second call should be cached")

    async def test_cache_force_refresh(self):
        g = self._guard(budget=10.0, token="abc")
        with mock.patch(
            "scraping.apify._fetch_apify_monthly_usage", side_effect=[4.0, 7.0]
        ) as mocked:
            v1 = await g.get_usage_usd()
            v2 = await g.get_usage_usd(force_refresh=True)
            self.assertEqual(v1, 4.0)
            self.assertEqual(v2, 7.0)
            self.assertEqual(mocked.call_count, 2)


class TestFetchApifyMonthlyUsage(unittest.TestCase):
    """_fetch_apify_monthly_usage parses Apify API responses."""

    def test_empty_token_returns_none(self):
        self.assertIsNone(_fetch_apify_monthly_usage(""))

    @mock.patch("scraping.apify.urllib.request.urlopen")
    def test_well_formed_payload(self, mock_urlopen):
        body = b'{"data":{"current":{"monthlyUsageUsd":3.14}}}'
        mock_urlopen.return_value.__enter__.return_value.read.return_value = body
        usage = _fetch_apify_monthly_usage("token")
        self.assertEqual(usage, 3.14)

    @mock.patch("scraping.apify.urllib.request.urlopen")
    def test_malformed_payload_returns_none(self, mock_urlopen):
        body = b'{"unexpected":"shape"}'
        mock_urlopen.return_value.__enter__.return_value.read.return_value = body
        self.assertIsNone(_fetch_apify_monthly_usage("token"))

    @mock.patch("scraping.apify.urllib.request.urlopen")
    def test_non_json_returns_none(self, mock_urlopen):
        mock_urlopen.return_value.__enter__.return_value.read.return_value = b"not json"
        self.assertIsNone(_fetch_apify_monthly_usage("token"))

    @mock.patch("scraping.apify.urllib.request.urlopen", side_effect=TimeoutError)
    def test_timeout_returns_none(self, _mock):
        self.assertIsNone(_fetch_apify_monthly_usage("token"))


class TestSingletonGuard(unittest.TestCase):
    def test_get_default_budget_guard_returns_singleton(self):
        a = get_default_budget_guard()
        b = get_default_budget_guard()
        self.assertIs(a, b)


if __name__ == "__main__":
    unittest.main()
