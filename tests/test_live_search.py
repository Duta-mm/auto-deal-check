"""Tests for live Georgian market and Copart/IAAI search using mocked grounding."""

from __future__ import annotations

import json

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.main import app
from backend.market.live_search import (
    build_copart_search_url,
    build_direct_search_links,
    build_myauto_search_url,
    search_live_georgian_listings,
)

client = TestClient(app)


class TestLiveSearch:
    def test_direct_search_urls_and_accurate_myauto_mapping(self) -> None:
        copart = build_copart_search_url("Toyota", "Camry", 2022)
        assert copart == "https://www.copart.com/lotSearchResults?free=true&query=2022+Toyota+Camry"

        # Known mansNModels entries -> exact filtered MyAuto URLs
        assert "mansNModels=41.1089&yearFrom=2021&yearTo=2023" in build_myauto_search_url("Toyota", "Camry", 2022)
        assert "mansNModels=14.358&yearFrom=2020&yearTo=2022" in build_myauto_search_url("Honda", "HR-V", 2021)
        assert "mansNModels=14.358&yearFrom=2020&yearTo=2022" in build_myauto_search_url("Honda", "HR-V LX", 2021)
        assert "mansNModels=14.348&yearFrom=2019&yearTo=2021" in build_myauto_search_url("Honda", "Civic", 2020)
        assert "mansNModels=16.404&yearFrom=2018&yearTo=2020" in build_myauto_search_url("Hyundai", "Santa Fe", 2019)
        assert "mansNModels=39.1925&yearFrom=2020&yearTo=2022" in build_myauto_search_url("Subaru", "Crosstrek", 2021)
        assert "mansNModels=39.1698&yearFrom=2020&yearTo=2022" in build_myauto_search_url("Subaru", "Outback", 2021)

        # Unknown model ID -> direct myauto.ge manufacturer URL (NEVER google.com)
        myauto_other = build_myauto_search_url("Toyota", "Avalon", 2020)
        assert myauto_other.startswith("https://www.myauto.ge/ka/s/iyideba-manqanebi")
        assert "mansNModels=41&yearFrom=2019&yearTo=2021" in myauto_other
        assert "google.com" not in myauto_other
        assert "?keyword=" not in myauto_other

        # Unknown make -> still direct myauto.ge URL (never google.com)
        myauto_unknown = build_myauto_search_url("UnknownMake", "MysteryCar", 2021)
        assert myauto_unknown.startswith("https://www.myauto.ge/ka/s/iyideba-manqanebi")
        assert "google.com" not in myauto_unknown

        links = build_direct_search_links("Toyota", "Camry", 2022)
        sites = {item["site"] for item in links}
        assert sites == {"Copart.com", "MyAuto.ge", "Autospot.ge", "Autopapa.ge"}

    def test_nhtsa_recalls_cache_and_timeout_fallback(self) -> None:
        from backend.auctions.recalls import clear_recalls_cache, get_vehicle_recalls

        clear_recalls_cache()
        calls = 0

        def ok_handler(request: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "Component": "FUEL SYSTEM, GASOLINE",
                            "Summary": "Fuel pump may fail.",
                            "NHTSACampaignNumber": "21V123000",
                        },
                        {
                            "Component": "AIR BAGS",
                            "Summary": "Sensor issue.",
                            "NHTSACampaignNumber": "21V456000",
                        },
                    ]
                },
            )

        with httpx.Client(transport=httpx.MockTransport(ok_handler)) as hc:
            first = get_vehicle_recalls("Honda", "HR-V LX", 2021, client=hc, now=1000.0)
            second = get_vehicle_recalls("Honda", "HR-V", 2021, client=hc, now=2000.0)

        assert first["available"] is True
        assert first["cached"] is False
        assert first["recall_count"] == 2
        assert len(first["top_recalls"]) == 2
        assert first["top_recalls"][0]["component"] == "FUEL SYSTEM, GASOLINE"
        assert second["cached"] is True
        assert calls == 1

        # Timeout fallback returns graceful unavailable response
        clear_recalls_cache()

        def timeout_handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("timeout")

        with httpx.Client(transport=httpx.MockTransport(timeout_handler)) as hc:
            fb = get_vehicle_recalls("Toyota", "Camry", 2022, client=hc)

        assert fb["available"] is False
        assert fb["recall_count"] == 0
        assert fb["top_recalls"] == []

    def test_copart_photo_urls_allowlist_and_recalls_endpoint(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from backend.auctions.decoder import _extract_copart_photo_urls

        urls = _extract_copart_photo_urls(
            {
                "tims": "https://cs.copart.com/v1/AUTH/lot/1.jpg",
                "lotImages": [
                    "http://cs.copart.com/insecure.jpg",
                    "https://evil.example.com/phish.jpg",
                    {"url": "https://vis.iaai.com/pic/2.jpg"},
                    {"fullUrl": "https://cs.copart.com/v1/AUTH/lot/3.jpg"},
                    {"link": "https://cs.copart.com/v1/AUTH/lot/4.jpg"},
                    {"link": "https://cs.copart.com/v1/AUTH/lot/5.jpg"},
                ],
            }
        )
        assert len(urls) == 4
        assert all(u.startswith("https://") for u in urls)
        assert not any("evil.example.com" in u for u in urls)

        monkeypatch.setattr(
            "backend.main.get_vehicle_recalls",
            lambda make, model, year: {
                "available": True,
                "make": make,
                "model": model,
                "year": year,
                "recall_count": 0,
                "top_recalls": [],
                "cached": False,
            },
        )
        res = client.get("/api/recalls?make=Honda&model=HR-V&year=2021")
        assert res.status_code == 200
        assert res.json()["recall_count"] == 0

    def test_grounding_redirect_urls_classified_by_title_and_no_json_mime(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("GEMINI_API_KEY", "test-key")
        captured: dict = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured["body"] = json.loads(request.content.decode("utf-8"))
            return httpx.Response(
                200,
                json={
                    "candidates": [
                        {
                            "content": {
                                "parts": [
                                    {"text": "2022 Toyota Camry საქართველოში ღირს $17,000–$22,000."}
                                ]
                            },
                            "groundingMetadata": {
                                "groundingChunks": [
                                    {
                                        "web": {
                                            "uri": "https://vertexaisearch.cloud.google.com/grounding-api-redirect/AAA111",
                                            "title": "myauto.ge - Toyota Camry 2022",
                                        }
                                    },
                                    {
                                        "web": {
                                            "uri": "https://vertexaisearch.cloud.google.com/grounding-api-redirect/BBB222",
                                            "title": "autopapa.ge - იყიდება Toyota Camry",
                                        }
                                    },
                                    {
                                        "web": {
                                            "uri": "https://vertexaisearch.cloud.google.com/grounding-api-redirect/CCC333",
                                            "title": "copart.com - Lot 58492013 Toyota Camry",
                                        }
                                    },
                                    {
                                        "web": {
                                            "uri": "https://vertexaisearch.cloud.google.com/grounding-api-redirect/DDD444",
                                            "title": "iaai.com - Vehicle Detail 2022 Camry",
                                        }
                                    },
                                    {
                                        "web": {
                                            "uri": "https://vertexaisearch.cloud.google.com/grounding-api-redirect/AAA111",
                                            "title": "duplicate",
                                        }
                                    },
                                    {
                                        "web": {
                                            "uri": "javascript:alert(1)",
                                            "title": "unsafe myauto.ge",
                                        }
                                    },
                                ]
                            },
                        }
                    ]
                },
            )

        with httpx.Client(transport=httpx.MockTransport(handler)) as http_client:
            result = search_live_georgian_listings("Toyota", "Camry", 2022, client=http_client)

        assert captured["body"]["tools"] == [{"google_search": {}}]
        # Critical regression check: responseMimeType must NOT be sent with google_search tool
        assert "responseMimeType" not in captured["body"].get("generationConfig", {})

        assert result["source"] == "gemini_grounded"
        assert "$17,000" in result["summary_ka"]
        assert len(result["georgian_listings"]) == 2
        assert {g["domain"] for g in result["georgian_listings"]} == {"myauto.ge", "autopapa.ge"}
        assert len(result["copart_listings"]) == 2
        assert {c["domain"] for c in result["copart_listings"]} == {"copart.com", "iaai.com"}
        assert len(result["listings"]) == 4

    def test_http_error_logs_status_and_reason_without_key(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        monkeypatch.setenv("GEMINI_API_KEY", "secret-key-xyz")

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                400,
                json={"error": {"message": "Bad request secret-key-xyz"}},
            )

        with caplog.at_level("WARNING", logger="backend.market.live_search"):
            with httpx.Client(transport=httpx.MockTransport(handler)) as http_client:
                result = search_live_georgian_listings("Toyota", "Camry", 2022, client=http_client)

        assert result["source"] == "fallback"
        assert "400" in caplog.text
        assert "secret-key-xyz" not in caplog.text

    def test_fallback_without_key_returns_direct_links(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("GEMINI_API_KEY", "")
        result = search_live_georgian_listings("BMW", "X5", 2021)
        assert result["source"] == "fallback"
        assert result["georgian_listings"] == []
        assert result["copart_listings"] == []
        assert "copart.com/lotSearchResults" in result["copart_search_url"]
        assert result["myauto_search_url"].startswith("https://www.myauto.ge/ka/s/iyideba-manqanebi")
        assert "mansNModels=3&yearFrom=2020&yearTo=2022" in result["myauto_search_url"]
        assert "google.com" not in result["myauto_search_url"]
        assert len(result["direct_search_links"]) == 4

    def test_api_live_listings_endpoint(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(
            "backend.main.search_live_georgian_listings",
            lambda make, model, year=None: {
                "source": "gemini_grounded",
                "query": f"{year} {make} {model}",
                "summary_ka": "ტესტ შეჯამება",
                "georgian_listings": [{"title": "Camry", "url": "https://www.myauto.ge/ka/pr/1", "domain": "myauto.ge"}],
                "copart_listings": [{"title": "Lot 123", "url": "https://www.copart.com/lot/123", "domain": "copart.com"}],
                "listings": [
                    {"title": "Camry", "url": "https://www.myauto.ge/ka/pr/1", "domain": "myauto.ge"},
                    {"title": "Lot 123", "url": "https://www.copart.com/lot/123", "domain": "copart.com"},
                ],
                "copart_search_url": build_copart_search_url(make, model, year),
                "myauto_search_url": build_myauto_search_url(make, model, year),
                "direct_search_links": build_direct_search_links(make, model, year),
            },
        )
        response = client.post(
            "/api/market/live-listings",
            json={"make": "Toyota", "model": "Camry", "year": 2022},
        )
        assert response.status_code == 200
        data = response.json()
        assert data["source"] == "gemini_grounded"
        assert len(data["georgian_listings"]) == 1
        assert len(data["copart_listings"]) == 1
