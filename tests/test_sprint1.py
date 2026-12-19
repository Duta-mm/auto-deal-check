"""Sprint 1 tests: buyer profiles, max-bid mode, data_sources, SSRF, and rate limiting."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import backend.main as main_module
from backend.auctions.decoder import parse_auction_url, validate_allowed_auction_url
from backend.auctions.fees import AuctionHouse, calculate_auction_fees

client = TestClient(main_module.app)


class TestBuyerProfilesAndBidModes:
    def test_copart_unsecured_higher_than_secured_and_125pct_over_15k(self) -> None:
        secured = calculate_auction_fees(
            AuctionHouse.COPART, 20000.0, buyer_profile="standard_secured"
        )
        unsecured = calculate_auction_fees(
            AuctionHouse.COPART, 20000.0, buyer_profile="standard_unsecured"
        )
        assert secured.buyer_fee_usd == pytest.approx(20000.0 * 0.075)
        assert unsecured.buyer_fee_usd == pytest.approx(20000.0 * 0.125)
        assert unsecured.total_usd > secured.total_usd
        assert unsecured.source
        assert unsecured.last_updated == "2026-12"

    def test_copart_pre_bid_lower_than_live(self) -> None:
        live = calculate_auction_fees(AuctionHouse.COPART, 8000.0, bid_mode="live")
        pre = calculate_auction_fees(AuctionHouse.COPART, 8000.0, bid_mode="pre_bid")
        assert pre.bid_mode == "pre_bid"
        assert pre.internet_bid_fee_usd < live.internet_bid_fee_usd

    def test_iaai_high_volume_official_tiers(self) -> None:
        low = calculate_auction_fees(AuctionHouse.IAAI, 50.0, buyer_profile="high_volume")
        mid = calculate_auction_fees(AuctionHouse.IAAI, 14000.0, buyer_profile="high_volume")
        high = calculate_auction_fees(AuctionHouse.IAAI, 20000.0, buyer_profile="high_volume")
        std_high = calculate_auction_fees(AuctionHouse.IAAI, 20000.0, buyer_profile="standard_volume")

        assert low.buyer_fee_usd == pytest.approx(1.0)
        assert mid.buyer_fee_usd == pytest.approx(890.0)
        assert high.buyer_fee_usd == pytest.approx(20000.0 * 0.06)
        assert high.buyer_fee_usd < std_high.buyer_fee_usd

    def test_invalid_profile_or_bid_mode_raises(self) -> None:
        with pytest.raises(ValueError, match="buyer_profile"):
            calculate_auction_fees(AuctionHouse.COPART, 5000.0, buyer_profile="vip_fake")
        with pytest.raises(ValueError, match="bid_mode"):
            calculate_auction_fees(AuctionHouse.COPART, 5000.0, bid_mode="phone")


class TestDataSourcesAndOptions:
    def test_calculate_includes_data_sources_with_confidence(self) -> None:
        response = client.post(
            "/api/calculate",
            json={
                "make": "Toyota",
                "model": "Camry",
                "auction": "copart",
                "buyer_profile": "standard_unsecured",
                "bid_mode": "pre_bid",
                "hammer_price_usd": 8000,
                "origin_state": "GA",
                "model_year": 2022,
                "engine_cc": 2500,
                "fuel_type": "hybrid",
                "usd_to_gel_rate": 2.70,
            },
        )
        assert response.status_code == 200
        data = response.json()
        assert data["auction_fees"]["buyer_profile"] == "standard_unsecured"
        assert data["auction_fees"]["bid_mode"] == "pre_bid"

        sources = {s["key"]: s for s in data["data_sources"]}
        assert set(sources.keys()) == {"fx", "customs", "auction", "shipping", "repair"}
        assert sources["customs"]["confidence"] == "official"
        assert sources["auction"]["confidence"] == "official"
        assert sources["shipping"]["confidence"] == "estimated"
        assert sources["repair"]["confidence"] == "estimated"

    def test_options_exposes_buyer_profiles_and_bid_modes(self) -> None:
        response = client.get("/api/options")
        assert response.status_code == 200
        data = response.json()
        copart_profiles = {p["value"] for p in data["buyer_profiles"]["copart"]}
        iaai_profiles = {p["value"] for p in data["buyer_profiles"]["iaai"]}
        assert {"standard_secured", "standard_unsecured"} == copart_profiles
        assert {"standard_volume", "high_volume"} == iaai_profiles
        assert {b["value"] for b in data["bid_modes"]} == {"live", "pre_bid"}


class TestMaxBidEndpoint:
    def test_max_bid_fits_budget_and_leaves_small_reserve(self) -> None:
        response = client.post(
            "/api/max-bid",
            json={
                "target_total_budget_usd": 14000,
                "make": "Toyota",
                "model": "Camry",
                "auction": "copart",
                "buyer_profile": "standard_secured",
                "bid_mode": "live",
                "origin_state": "GA",
                "model_year": 2022,
                "engine_cc": 2500,
                "fuel_type": "hybrid",
                "damage_type": "front_end",
                "use_damage_estimate": True,
                "usd_to_gel_rate": 2.70,
            },
        )
        assert response.status_code == 200
        data = response.json()
        assert data["fits_budget"] is True
        assert data["max_auction_bid_usd"] >= 1000.0
        assert data["remaining_reserve_usd"] >= 0.0
        total_mid = data["calculation"]["all_in_total"]["mid"]["usd"]
        assert total_mid <= 14000.0
        assert data["remaining_reserve_usd"] == pytest.approx(round(14000.0 - total_mid, 2))

    def test_max_bid_returns_fits_false_when_budget_too_low(self) -> None:
        response = client.post(
            "/api/max-bid",
            json={
                "target_total_budget_usd": 1500,
                "make": "BMW",
                "model": "X5",
                "auction": "copart",
                "origin_state": "CA",
                "model_year": 2018,
                "engine_cc": 3000,
                "fuel_type": "petrol",
                "usd_to_gel_rate": 2.70,
            },
        )
        assert response.status_code == 200
        data = response.json()
        assert data["fits_budget"] is False
        assert data["max_auction_bid_usd"] == 0.0
        assert data["calculation"] is None


class TestSsrfProtection:
    @pytest.mark.parametrize(
        "bad_url",
        [
            "http://localhost/lot/123",
            "http://127.0.0.1:8000/api/health",
            "http://169.254.169.254/latest/meta-data/",
            "https://192.168.1.1/lot/123",
            "https://10.0.0.1/lot/123",
            "https://copart.com.evil.com/lot/123",
            "https://evil-iaai.com/VehicleDetail/123",
            "file:///etc/passwd",
            "ftp://copart.com/lot/123",
        ],
    )
    def test_blocks_ssrf_and_untrusted_hosts(self, bad_url: str) -> None:
        with pytest.raises(ValueError):
            validate_allowed_auction_url(bad_url)
        with pytest.raises(ValueError):
            parse_auction_url(bad_url)

    def test_allows_official_copart_and_iaai_hosts(self) -> None:
        auction, url = validate_allowed_auction_url("https://www.copart.com/lot/12345")
        assert auction == "copart"
        assert url.startswith("https://www.copart.com")

        auction2, url2 = validate_allowed_auction_url("http://iaai.com/VehicleDetail/12345")
        assert auction2 == "iaai"
        assert url2.startswith("https://iaai.com")


class TestRateLimiter:
    def setup_method(self) -> None:
        main_module.ai_rate_limiter.reset()
        self._orig_limit = main_module.ai_rate_limiter.max_requests

    def teardown_method(self) -> None:
        main_module.ai_rate_limiter.max_requests = self._orig_limit
        main_module.ai_rate_limiter.reset()

    def test_rate_limit_returns_429_after_threshold(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("GEMINI_API_KEY", "")
        main_module.ai_rate_limiter.max_requests = 2

        payload = {
            "query": "ეკონომიური ჰიბრიდი $14,000",
            "usd_to_gel_rate": 2.70,
        }
        assert client.post("/api/recommend", json=payload).status_code == 200
        assert client.post("/api/recommend", json=payload).status_code == 200
        blocked = client.post("/api/recommend", json=payload)
        assert blocked.status_code == 429
        assert "ლიმიტი" in blocked.json()["detail"]

        main_module.ai_rate_limiter.reset()
        assert client.post("/api/recommend", json=payload).status_code == 200


def test_frontend_contains_sprint1_controls() -> None:
    response = client.get("/")
    assert response.status_code == 200
    html = response.text
    for marker in (
        "modeMaxBidBtn",
        "maxBidBanner",
        "shareBtn",
        "historyCard",
        "dataSourcesBar",
        "buyer_profile",
        "bid_mode",
    ):
        assert marker in html
