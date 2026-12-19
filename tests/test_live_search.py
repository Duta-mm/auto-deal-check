"""Tests for live Georgian market search using mocked Gemini Google Search Grounding."""

from __future__ import annotations

import json

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.main import app
from backend.market.live_search import (
    build_direct_search_links,
    search_live_georgian_listings,
)

client = TestClient(app)


class TestLiveSearch:
    def test_direct_search_links_cover_three_sites(self) -> None:
        links = build_direct_search_links("Toyota", "Camry", 2022)
        sites = {item["site"] for item in links}
        assert sites == {"MyAuto.ge", "Autospot.ge", "Autopapa.ge"}
        assert all("Camry" in item["url"] for item in links)

    def test_grounding_chunks_extracted_and_prioritized(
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
        urls = [item["url"] for item in result["listings"]]
        assert urls == [
            "https://www.myauto.ge/ka/pr/12345",
            "https://autopapa.ge/ge/toyota/camry/999",
            "https://example.com/other",
        ]

    def test_fallback_without_key_returns_direct_links(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("GEMINI_API_KEY", "")
        result = search_live_georgian_listings("BMW", "X5", 2021)
        assert result["source"] == "fallback"
        assert result["listings"] == []
        assert len(result["direct_search_links"]) == 3

    def test_api_live_listings_endpoint(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(
            "backend.main.search_live_georgian_listings",
            lambda make, model, year=None: {
                "source": "gemini_grounded",
                "query": f"{year} {make} {model}",
                "summary_ka": "ტესტ შეჯამება",
                "listings": [{"title": "Camry", "url": "https://www.myauto.ge/ka/pr/1", "domain": "myauto.ge"}],
                "direct_search_links": build_direct_search_links(make, model, year),
            },
        )
        response = client.post(
            "/api/market/live-listings",
            json={"make": "Toyota", "model": "Camry", "year": 2022},
        )
        assert response.status_code == 200
        assert response.json()["source"] == "gemini_grounded"
        assert len(response.json()["listings"]) == 1
