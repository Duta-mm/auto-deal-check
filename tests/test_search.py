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
