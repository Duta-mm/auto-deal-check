"""API integration tests for the AUTO DEAL CHECK FastAPI application."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import backend.main as main_module
from backend.auctions.decoder import DecodedVin
from backend.market.fx import ExchangeRateResult

client = TestClient(main_module.app)


def test_health_endpoint() -> None:
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_root_serves_frontend_html() -> None:
    response = client.get("/")
    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
    assert "AUTO DEAL CHECK" in response.text
    assert 'rel="icon" type="image/svg+xml"' in response.text
    assert 'href="/"' in response.text
    assert "tabBtnRec" in response.text
    assert "fxRefreshBtn" in response.text
    assert 'data-currency="gel"' in response.text
    assert "myAutoSearchLink" in response.text
    assert "heroInsight" in response.text
    assert "heroCopartLink" in response.text
    assert "heroMyAutoLink" in response.text
    # Ensure internal provider/fallback labels are hidden from end users
    assert "Gemini AI" not in response.text
    assert "საბაზისო ანალიზი" not in response.text
    assert "საბაზისო ალგორითმი" not in response.text


def test_fx_refresh_clears_cache_and_returns_fresh_rate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cleared = False

    def fake_clear() -> None:
        nonlocal cleared
        cleared = True

    monkeypatch.setattr(main_module, "clear_fx_cache", fake_clear)
    monkeypatch.setattr(
        main_module,
        "get_usd_to_gel_rate",
        lambda force_refresh=False: ExchangeRateResult(
            rate=2.7123,
            source="nbg",
            cached=False,
            currency_date="2026-12-19T00:00:00.000Z",
        ),
    )

    response = client.get("/api/fx/refresh")
    assert response.status_code == 200
    assert cleared is True
    data = response.json()
    assert data["usd_to_gel_rate"] == pytest.approx(2.7123)
    assert data["rate_source"] == "nbg"
    assert data["cached"] is False


def test_presets_endpoint() -> None:
    response = client.get("/api/presets")
    assert response.status_code == 200
    presets = response.json()["presets"]
    assert len(presets) >= 25
    assert any(p["label"] == "Toyota Camry" for p in presets)


def test_options_endpoint_returns_live_nbg_rate(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        main_module,
        "get_usd_to_gel_rate",
        lambda: ExchangeRateResult(rate=2.735, source="nbg", currency_date="2026-12-19"),
    )
    response = client.get("/api/options")
    assert response.status_code == 200
    data = response.json()

    state_codes = {s["code"] for s in data["states"]}
    assert {"GA", "NJ", "TX", "CA"}.issubset(state_codes)
    assert {a["value"] for a in data["auctions"]} == {"copart", "iaai"}
    assert {f["value"] for f in data["fuel_types"]} == {"petrol", "diesel", "hybrid", "electric"}
    assert {p["value"] for p in data["ports"]} == {"poti", "batumi"}
    assert {s["value"] for s in data["vehicle_sizes"]} == {"sedan", "suv", "pickup"}
    assert data["default_usd_to_gel_rate"] == pytest.approx(2.735)
    assert data["rate_source"] == "nbg"
    assert data["default_declaration_year"] == 2026


def test_smart_fill_with_copart_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "backend.auctions.decoder.fetch_copart_lot_details",
        lambda lot_id, **kwargs: None,
    )
    response = client.post(
        "/api/smart-fill",
        json={
            "input_text": "https://www.copart.com/lot/58492013/clean-title-2022-toyota-camry-se-ga-atlanta"
        },
    )
    assert response.status_code == 200
    data = response.json()
    assert data["input_type"] == "url"
    assert data["ok"] is True
    assert data["source_layer"] == "catalog_fallback"
    assert data["fields"]["auction"] == "copart"
    assert data["fields"]["lot_id"] == "58492013"
    assert data["fields"]["year"] == 2022
    assert data["fields"]["make"] == "Toyota"
    assert data["fields"]["state"] == "GA"
    assert data["fields"]["title_type"] == "clean"
    assert data["fields"]["engine_cc"] == 2500
    assert data["fields"]["market_price_usd"] == pytest.approx(19500.0)


def test_smart_fill_with_vin_mocked(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "backend.auctions.decoder.decode_vin",
        lambda vin, **kwargs: DecodedVin(
            ok=True,
            vin=vin,
            make="Toyota",
            model="Camry",
            year=2022,
            engine_cc=2500,
            fuel_type="petrol",
            vehicle_size="sedan",
        ),
    )
    response = client.post("/api/smart-fill", json={"input_text": "4T1G11AK5NU123456"})
    assert response.status_code == 200
    data = response.json()
    assert data["input_type"] == "vin"
    assert data["ok"] is True
    assert data["fields"]["make"] == "Toyota"
    assert data["fields"]["engine_cc"] == 2500


def test_smart_fill_unrecognized_input_returns_400() -> None:
    response = client.post("/api/smart-fill", json={"input_text": "random text"})
    assert response.status_code == 400


def test_calculate_valid_copart_petrol_with_market_comparison() -> None:
    payload = {
        "vehicle_label": "Toyota Camry SE",
        "make": "Toyota",
        "model": "Camry",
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
    assert data["rate_source"] == "custom"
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
    mc = data["market_comparison"]
    assert mc["market_source"] == "catalog"
    assert mc["verdict"] == "great_deal"
    assert mc["savings_usd"] > 0


def test_calculate_iaai_ev_uses_fallback_fx_and_custom_market_price(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        main_module,
        "get_usd_to_gel_rate",
        lambda: ExchangeRateResult(rate=2.70, source="fallback"),
    )
    payload = {
        "auction": "iaai",
        "hammer_price_usd": 12000,
        "origin_state": "ZZ",
        "model_year": 2023,
        "engine_cc": 0,
        "fuel_type": "electric",
        "destination_port": "batumi",
        "is_right_hand_drive": True,
        "custom_market_price_usd": 16000,
    }
    response = client.post("/api/calculate", json=payload)
    assert response.status_code == 200
    data = response.json()

    assert data["rate_source"] == "fallback"
    assert data["customs"]["excise_gel"] == pytest.approx(3000.0)
    assert data["customs"]["import_duty_gel"] == 0.0
    assert data["auction_fees"]["gate_fee_usd"] == pytest.approx(105.0)
    assert any("fallback" in w.lower() for w in data["warnings"])
    assert data["market_comparison"]["market_source"] == "custom"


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
