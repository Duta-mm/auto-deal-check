"""Tests for live Georgian market and Copart lot search using mocked grounding."""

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
    def test_direct_search_urls_and_links(self) -> None:
        copart = build_copart_search_url("Toyota", "Camry", 2022)
        myauto = build_myauto_search_url("Toyota", "Camry", 2022)
        assert copart == "https://www.copart.com/lotSearchResults?free=true&query=2022+Toyota+Camry"
        assert myauto == "https://www.myauto.ge/ka/s/?keyword=Toyota+Camry+2022"

        links = build_direct_search_links("Toyota", "Camry", 2022)
        sites = {item["site"] for item in links}
        assert sites == {"Copart.com", "MyAuto.ge", "Autospot.ge", "Autopapa.ge"}

    def test_grounding_chunks_split_georgian_and_copart_lists(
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
                                    {"web": {"uri": "https://example.com/other", "title": "Other"}},
                                    {"web": {"uri": "https://www.myauto.ge/ka/pr/12345", "title": "Toyota Camry 2022 MyAuto"}},
                                    {"web": {"uri": "https://www.myauto.ge/ka/pr/12345", "title": "Duplicate"}},
                                    {"web": {"uri": "https://autopapa.ge/ge/toyota/camry/999", "title": "Camry Autopapa"}},
                                    {"web": {"uri": "https://www.copart.com/lotSearchResults?query=camry", "title": "Copart Search"}},
                                    {"web": {"uri": "https://www.copart.com/lot/58492013/2022-toyota-camry", "title": "Copart Lot 58492013"}},
                                    {"web": {"uri": "javascript:alert(1)", "title": "Unsafe"}},
                                ]
                            },
                        }
                    ]
                },
            )

        with httpx.Client(transport=httpx.MockTransport(handler)) as http_client:
            result = search_live_georgian_listings("Toyota", "Camry", 2022, client=http_client)

        assert captured["body"]["tools"] == [{"google_search": {}}]
        assert result["source"] == "gemini_grounded"
        assert "$17,000" in result["summary_ka"]
        assert [item["url"] for item in result["georgian_listings"]] == [
            "https://www.myauto.ge/ka/pr/12345",
            "https://autopapa.ge/ge/toyota/camry/999",
        ]
        # Specific /lot/ link is placed ahead of generic Copart search link
        assert [item["url"] for item in result["copart_listings"]] == [
            "https://www.copart.com/lot/58492013/2022-toyota-camry",
            "https://www.copart.com/lotSearchResults?query=camry",
        ]
        assert len(result["listings"]) == 4

    def test_fallback_without_key_returns_direct_links(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("GEMINI_API_KEY", "")
        result = search_live_georgian_listings("BMW", "X5", 2021)
        assert result["source"] == "fallback"
        assert result["georgian_listings"] == []
        assert result["copart_listings"] == []
        assert "copart.com/lotSearchResults" in result["copart_search_url"]
        assert "myauto.ge/ka/s/" in result["myauto_search_url"]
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
