"""Unit tests for NBG FX client (mocked HTTP) and Georgian market comparison."""

from __future__ import annotations

import httpx
import pytest

from backend.market.comparison import (
    compare_with_georgian_market,
    get_vehicle_presets,
    load_market_catalog,
)
from backend.market.fx import (
    CACHE_TTL_SECONDS,
    DEFAULT_FALLBACK_RATE,
    clear_fx_cache,
    get_usd_to_gel_rate,
)


def _nbg_response(rate: float = 2.7425, quantity: int = 1) -> httpx.Response:
    return httpx.Response(
        200,
        json=[
            {
                "date": "2026-12-19T00:00:00.000Z",
                "currencies": [{"code": "USD", "quantity": quantity, "rate": rate}],
            }
        ],
    )


class TestNbgFxClient:
    def setup_method(self) -> None:
        clear_fx_cache()

    def teardown_method(self) -> None:
        clear_fx_cache()

    def test_fetches_nbg_rate_and_caches_for_six_hours(self) -> None:
        calls = 0

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            return _nbg_response(rate=2.7425 if calls == 1 else 2.8100)

        with httpx.Client(transport=httpx.MockTransport(handler)) as client:
            first = get_usd_to_gel_rate(client=client, now=1000.0)
            second = get_usd_to_gel_rate(client=client, now=1000.0 + CACHE_TTL_SECONDS - 10)
            third = get_usd_to_gel_rate(client=client, now=1000.0 + CACHE_TTL_SECONDS + 10)

        assert first.source == "nbg"
        assert first.cached is False
        assert first.rate == pytest.approx(2.7425)
        assert second.cached is True
        assert second.rate == pytest.approx(2.7425)
        assert third.cached is False
        assert third.rate == pytest.approx(2.8100)
        assert calls == 2

    def test_fallback_when_nbg_unavailable(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("network down")

        with httpx.Client(transport=httpx.MockTransport(handler)) as client:
            result = get_usd_to_gel_rate(client=client)

        assert result.source == "fallback"
        assert result.rate == pytest.approx(DEFAULT_FALLBACK_RATE)
        assert result.cached is False


class TestMarketComparison:
    def test_catalog_and_presets_loaded(self) -> None:
        catalog = load_market_catalog()
        presets = get_vehicle_presets()
        assert len(catalog) >= 55
        assert len(presets) == len(catalog)
        labels = {p["label"] for p in presets}
        assert {
            "Toyota Camry",
            "Toyota Prius",
            "Honda CR-V",
            "Tesla Model 3",
            "BMW 330i",
            "BMW X5",
            "Audi Q5",
            "Volkswagen Jetta",
            "Jeep Wrangler",
            "Porsche Macan",
        }.issubset(labels)

    def test_great_deal_by_percentage_and_by_amount(self) -> None:
        # Toyota Camry 2021-2024 median = 19500
        by_pct = compare_with_georgian_market(16000.0, make="Toyota", model="Camry", year=2022)
        assert by_pct.verdict == "great_deal"
        assert by_pct.savings_usd == pytest.approx(3500.0)
        assert by_pct.savings_pct == pytest.approx(17.9)
        assert by_pct.market_source == "catalog"
        assert "საორიენტაციო" in by_pct.note

        # Expensive car where savings = $2000 (< 12% of $30000, but >= $1500) -> great_deal
        by_usd = compare_with_georgian_market(
            28000.0, make="Porsche", model="Cayenne", year=2022, custom_market_price_usd=30000.0
        )
        assert by_usd.verdict == "great_deal"
        assert by_usd.market_source == "custom"
        assert by_usd.savings_usd == pytest.approx(2000.0)

    def test_borderline_verdict(self) -> None:
        # Custom $10,000 market vs $9,400 import -> $600 (6.0%) -> borderline
        result = compare_with_georgian_market(9400.0, custom_market_price_usd=10000.0)
        assert result.verdict == "borderline"
        assert result.savings_pct == pytest.approx(6.0)
        assert "რემონტ" in result.verdict_description

    def test_overpriced_verdict(self) -> None:
        result = compare_with_georgian_market(10200.0, custom_market_price_usd=10000.0)
        assert result.verdict == "overpriced"
        assert result.savings_usd == pytest.approx(-200.0)

    def test_no_market_data_for_unknown_model(self) -> None:
        result = compare_with_georgian_market(15000.0, make="Zastava", model="Yugo", year=2020)
        assert result.verdict == "no_market_data"
        assert result.market_median_usd is None
        assert "საორიენტაციო" in result.note
