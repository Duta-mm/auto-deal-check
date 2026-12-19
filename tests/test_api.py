"""API integration tests for the AUTO DEAL CHECK FastAPI application."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from backend.main import app

client = TestClient(app)


def test_health_endpoint() -> None:
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_root_serves_frontend_html() -> None:
    response = client.get("/")
    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
    assert "AUTO DEAL CHECK" in response.text


def test_options_endpoint_returns_expected_catalog() -> None:
    response = client.get("/api/options")
    assert response.status_code == 200
    data = response.json()

    state_codes = {s["code"] for s in data["states"]}
    assert {"GA", "NJ", "TX", "CA"}.issubset(state_codes)
    assert {a["value"] for a in data["auctions"]} == {"copart", "iaai"}
    assert {f["value"] for f in data["fuel_types"]} == {"petrol", "diesel", "hybrid", "electric"}
    assert {p["value"] for p in data["ports"]} == {"poti", "batumi"}
    assert {s["value"] for s in data["vehicle_sizes"]} == {"sedan", "suv", "pickup"}
    assert data["default_usd_to_gel_rate"] > 0
    assert data["default_declaration_year"] == 2026


def test_calculate_valid_copart_petrol() -> None:
    payload = {
        "vehicle_label": "Toyota Camry SE",
        "auction": "copart",
        "hammer_price_usd": 8000,
        "origin_state": "GA",
        "model_year": 2022,
        "engine_cc": 2000,
        "fuel_type": "petrol",
        "destination_port": "poti",
        "vehicle_size": "sedan",
        "is_operable": True,
        "is_clean_title": False,
        "repair_mid_usd": 1500,
        "usd_to_gel_rate": 2.70,
    }
    response = client.post("/api/calculate", json=payload)
    assert response.status_code == 200
    data = response.json()

    assert data["vehicle_label"] == "Toyota Camry SE"
    assert data["customs"]["excise_gel"] == pytest.approx(3000.0)
    assert data["customs"]["import_duty_gel"] == pytest.approx(120.0)
    assert data["customs"]["clearance_fees_total_gel"] == pytest.approx(480.0)
    assert data["auction_fees"]["buyer_fee_usd"] == pytest.approx(925.0)
    assert data["auction_fees"]["gate_fee_usd"] == pytest.approx(95.0)
    assert data["repair"]["mid"]["usd"] == pytest.approx(1500.0)
    assert data["repair"]["low"]["usd"] == pytest.approx(1200.0)
    assert data["repair"]["high"]["usd"] == pytest.approx(1800.0)
    assert data["all_in_total"]["mid"]["usd"] == pytest.approx(
        data["landed_total"]["mid"]["usd"] + data["repair"]["mid"]["usd"]
    )


def test_calculate_iaai_clean_ev_and_fallback_state_warning() -> None:
    payload = {
        "auction": "iaai",
        "hammer_price_usd": 12000,
        "origin_state": "ZZ",
        "model_year": 2023,
        "engine_cc": 0,
        "fuel_type": "electric",
        "destination_port": "batumi",
        "is_right_hand_drive": True,
    }
    response = client.post("/api/calculate", json=payload)
    assert response.status_code == 200
    data = response.json()

    assert data["customs"]["excise_gel"] == pytest.approx(3000.0)
    assert data["customs"]["import_duty_gel"] == 0.0
    assert data["auction_fees"]["gate_fee_usd"] == pytest.approx(105.0)
    assert any("fallback" in w.lower() for w in data["warnings"])


def test_calculate_schema_validation_returns_422() -> None:
    response = client.post(
        "/api/calculate",
        json={
            "auction": "unknown",
            "hammer_price_usd": -100,
            "origin_state": "GA",
            "model_year": 2022,
            "engine_cc": 2000,
            "fuel_type": "petrol",
        },
    )
    assert response.status_code == 422


def test_calculate_domain_validation_returns_400() -> None:
    # Petrol car with 0 engine displacement passes Pydantic schema (ge=0 for EVs)
    # and must be rejected cleanly with HTTP 400 by domain validation.
    response = client.post(
        "/api/calculate",
        json={
            "auction": "copart",
            "hammer_price_usd": 5000,
            "origin_state": "GA",
            "model_year": 2022,
            "engine_cc": 0,
            "fuel_type": "petrol",
        },
    )
    assert response.status_code == 400
    assert "engine_cc" in response.json()["detail"]


def test_cors_allows_localhost_3000() -> None:
    response = client.options(
        "/api/health",
        headers={
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert response.status_code == 200
    assert response.headers.get("access-control-allow-origin") == "http://localhost:3000"
