"""Tests for Georgian/Latin/mixed vehicle search and expanded catalog."""

from __future__ import annotations

from fastapi.testclient import TestClient

from backend.ai.advisor import _build_gemini_prompt
from backend.main import app
from backend.market.comparison import load_market_catalog
from backend.market.search import resolve_vehicle_query

client = TestClient(app)


def test_catalog_has_100_plus_models_and_clean_formatting() -> None:
    catalog = load_market_catalog()
    assert len(catalog) >= 100

    by_id = {m["id"]: m for m in catalog}
    assert by_id["mazda-3"]["model"] == "Mazda3"
    assert by_id["mercedes-c300"]["model"] == "C 300"
    assert by_id["mercedes-e350"]["model"] == "E 350"
    assert by_id["porsche-cayenne"]["make"] == "Porsche"
    assert by_id["porsche-taycan"]["default_fuel_type"] == "electric"
    assert by_id["ford-f150"]["default_vehicle_size"] == "pickup"
    assert by_id["dodge-charger"]["make"] == "Dodge"
    assert by_id["volvo-xc90"]["make"] == "Volvo"
    assert by_id["land-rover-evoque"]["make"] == "Land Rover"
    assert by_id["mitsubishi-outlander"]["make"] == "Mitsubishi"
    assert by_id["acura-rdx"]["make"] == "Acura"
    assert by_id["infiniti-q50"]["make"] == "Infiniti"
    assert by_id["gmc-terrain"]["make"] == "GMC"
    assert by_id["mini-cooper"]["make"] == "MINI"


def test_georgian_and_mixed_vehicle_search_resolution() -> None:
    porsche = resolve_vehicle_query("პორშე")
    assert porsche is not None
    assert porsche["kind"] == "brand"
    assert porsche["make"] == "Porsche"
    assert porsche["model"] == ""

    cayenne = resolve_vehicle_query("პორშე კაიენი")
    assert cayenne is not None
    assert cayenne["kind"] == "model"
    assert cayenne["make"] == "Porsche"
    assert cayenne["model"] == "Cayenne"

    bmw_x5 = resolve_vehicle_query("bmw x5")
    assert bmw_x5 is not None
    assert bmw_x5["kind"] == "model"
    assert bmw_x5["make"] == "BMW"
    assert bmw_x5["model"] == "X5"

    bmw_x5_mixed = resolve_vehicle_query("bmw იქს 5")
    assert bmw_x5_mixed is not None
    assert bmw_x5_mixed["make"] == "BMW"
    assert bmw_x5_mixed["model"] == "X5"

    camry_yr = resolve_vehicle_query("ქემრი 2021")
    assert camry_yr is not None
    assert camry_yr["kind"] == "model"
    assert camry_yr["make"] == "Toyota"
    assert camry_yr["model"] == "Camry"
    assert camry_yr["year"] == 2021

    macan_mixed = resolve_vehicle_query("პორშე macan")
    assert macan_mixed is not None
    assert macan_mixed["make"] == "Porsche"
    assert macan_mixed["model"] == "Macan"

    merc = resolve_vehicle_query("mercedes")
    assert merc is not None
    assert merc["kind"] == "brand"
    assert merc["make"] == "Mercedes-Benz"
    assert merc["model"] == ""


def test_smart_fill_endpoint_accepts_georgian_and_mixed_queries() -> None:
    r_brand = client.post("/api/smart-fill", json={"input_text": "პორშე"})
    assert r_brand.status_code == 200
    d_brand = r_brand.json()
    assert d_brand["ok"] is True
    assert d_brand["brand_only"] is True
    assert d_brand["fields"]["make"] == "Porsche"
    assert d_brand["fields"]["model"] is None

    r_model = client.post("/api/smart-fill", json={"input_text": "ქემრი 2021"})
    assert r_model.status_code == 200
    d_model = r_model.json()
    assert d_model["ok"] is True
    assert d_model["fields"]["make"] == "Toyota"
    assert d_model["fields"]["model"] == "Camry"
    assert d_model["fields"]["year"] == 2021

    # Random non-car text still returns 400
    r_bad = client.post("/api/smart-fill", json={"input_text": "შემთხვევითი გაუგებარი ტექსტი xyz123"})
    assert r_bad.status_code == 400


def test_advisor_prompt_uses_natural_georgian_auto_terms() -> None:
    prompt = _build_gemini_prompt(
        car_data={"make": "Toyota", "model": "Camry", "year": 2022},
        calculation_result={},
        market_comparison={},
        listing_notes="front end",
        image_count=0,
    )
    assert "ცხაურა/აბლიცოვკა" in prompt
    assert "ტაითლი" in prompt
    assert "ლანჟერონი" in prompt
    assert "გრუში" in prompt


def test_lot_photo_proxy_ssrf_and_allowlisted_success(monkeypatch) -> None:
    import httpx
    import backend.main as main_module
    from backend.auctions.decoder import _extract_copart_photo_urls

    # SSRF / disallowed URLs must return 400
    for bad_url in (
        "http://cs.copart.com/photo.jpg",
        "https://evil.example.com/photo.jpg",
        "https://127.0.0.1/photo.jpg",
        "https://169.254.169.254/latest/meta-data/",
        "https://cs.copart.com.evil.com/photo.jpg",
    ):
        res = client.get("/api/lot-photo", params={"url": bad_url})
        assert res.status_code == 400, f"Expected 400 for {bad_url}, got {res.status_code}"

    # Mocked allowlisted photo fetch returns image + 1h Cache-Control
    orig_fetch = main_module._fetch_lot_photo_bytes

    def fake_fetch(raw_url: str, **kwargs):
        assert raw_url == "https://cs.copart.com/v1/AUTH_svc/lot1.jpg"
        return b"\xff\xd8\xff\xe0fakejpeg", "image/jpeg"

    monkeypatch.setattr(main_module, "_fetch_lot_photo_bytes", fake_fetch)
    ok_res = client.get("/api/lot-photo", params={"url": "https://cs.copart.com/v1/AUTH_svc/lot1.jpg"})
    assert ok_res.status_code == 200
    assert ok_res.headers["content-type"] == "image/jpeg"
    assert "max-age=3600" in ok_res.headers.get("cache-control", "")
    assert ok_res.content.startswith(b"\xff\xd8")

    # Real _fetch_lot_photo_bytes enforces redirect SSRF and non-image rejection
    def bad_redirect_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"Location": "https://evil.example.com/x.jpg"})

    with httpx.Client(transport=httpx.MockTransport(bad_redirect_handler)) as c:
        try:
            orig_fetch("https://cs.copart.com/a.jpg", client=c)
            raise AssertionError("Should reject redirect to disallowed host")
        except ValueError:
            pass

    # Extract up to 3 photos from dynamicLotDetails and nested lotImages links
    urls = _extract_copart_photo_urls(
        {
            "tims": "https://cs.copart.com/p1.jpg",
            "dynamicLotDetails": {
                "lotImages": [
                    {"link": [{"url": "https://cs.copart.com/p2.jpg"}]},
                    {"fullUrl": "https://vis.iaai.com/p3.jpg"},
                    {"url": "https://evil.example.com/blocked.jpg"},
                    {"url": "https://cs.copart.com/p4.jpg"},
                ]
            },
        },
        limit=3,
    )
    assert urls == [
        "https://cs.copart.com/p1.jpg",
        "https://cs.copart.com/p2.jpg",
        "https://vis.iaai.com/p3.jpg",
    ]


def test_ai_review_auto_fetches_lot_photo_urls(monkeypatch) -> None:
    import backend.main as main_module

    captured: dict = {}

    def fake_download(urls: list[str]) -> list[dict[str, str]]:
        captured["urls"] = urls
        return [{"mime_type": "image/jpeg", "data_base64": "ZmFrZQ=="}]

    def fake_analyze(**kwargs):
        captured["images"] = kwargs["images"]
        return {
            "source": "gemini",
            "risk_level": "medium",
            "headline": "ტესტი",
            "pros": ["ა", "ბ"],
            "risks": ["გ", "დ"],
            "checklist": ["1", "2", "3"],
            "photo_notes": "წინასწარი ფოტო-შეფასება.",
            "repair_breakdown": None,
        }

    monkeypatch.setattr(main_module, "_download_auto_lot_images", fake_download)
    monkeypatch.setattr(main_module, "analyze_deal", fake_analyze)

    res = client.post(
        "/api/ai-review",
        json={
            "make": "Toyota",
            "model": "Camry",
            "auction": "copart",
            "hammer_price_usd": 9000,
            "origin_state": "GA",
            "model_year": 2022,
            "engine_cc": 2500,
            "fuel_type": "petrol",
            "photo_urls": ["https://cs.copart.com/v1/lot1.jpg"],
        },
    )
    assert res.status_code == 200
    assert captured["urls"] == ["https://cs.copart.com/v1/lot1.jpg"]
    assert len(captured["images"]) == 1
    assert captured["images"][0]["mime_type"] == "image/jpeg"
