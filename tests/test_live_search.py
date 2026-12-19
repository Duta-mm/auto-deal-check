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

        # Known mansNModels entry -> exact filtered MyAuto URL
        myauto_camry = build_myauto_search_url("Toyota", "Camry", 2022)
        assert myauto_camry == (
            "https://www.myauto.ge/ka/s/iyideba-manqanebi"
            "?vehicleType=0&bargainType=0&mansNModels=41.1089&yearFrom=2021&yearTo=2023&currId=1"
        )

        # Unknown model ID -> direct Google site:myauto.ge search (never broken ?keyword=)
        myauto_other = build_myauto_search_url("Toyota", "Avalon", 2020)
        assert "google.com/search?q=site%3Amyauto.ge+2020+Toyota+Avalon" in myauto_other
        assert "?keyword=" not in myauto_other

        links = build_direct_search_links("Toyota", "Camry", 2022)
        sites = {item["site"] for item in links}
        assert sites == {"Copart.com", "MyAuto.ge", "Autospot.ge", "Autopapa.ge"}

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
        assert "google.com/search?q=site%3Amyauto.ge" in result["myauto_search_url"]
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
