"""Unit tests for Copart/IAAI URL parsing and NHTSA VIN decoding (mocked HTTP)."""

from __future__ import annotations

import httpx
import pytest

from backend.auctions.decoder import (
    decode_vin,
    estimate_repair_from_damage,
    extract_vin_from_text,
    fetch_copart_lot_details,
    is_vin,
    parse_auction_url,
    smart_analyze_input,
)


def _make_mock_client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


class TestAuctionUrlParser:
    def test_copart_full_slug(self) -> None:
        url = "https://www.copart.com/lot/58492013/clean-title-2022-toyota-camry-se-ga-atlanta-south"
        parsed = parse_auction_url(url)
        assert parsed.auction == "copart"
        assert parsed.lot_id == "58492013"
        assert parsed.title_type == "clean"
        assert parsed.year == 2022
        assert parsed.make == "Toyota"
        assert parsed.model == "Camry SE"
        assert parsed.state == "GA"

    def test_copart_canadian_province_and_city_stripped_from_model(self) -> None:
        url = "https://www.copart.com/lot/77665544/salvage-2019-bmw-x1-xdrive28i-nb-moncton"
        parsed = parse_auction_url(url)
        assert parsed.auction == "copart"
        assert parsed.year == 2019
        assert parsed.make == "BMW"
        assert parsed.model == "X1 xDrive28i"
        assert parsed.state is None

        us_url = "https://www.copart.com/lot/77665545/clean-title-2021-toyota-camry-ny-buffalo"
        us_parsed = parse_auction_url(us_url)
        assert us_parsed.make == "Toyota"
        assert us_parsed.model == "Camry"
        assert us_parsed.state == "NY"

    def test_copart_live_details_strips_location_suffix_from_model(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "data": {
                        "lotDetails": {
                            "hb": 7200,
                            "lcy": 2019,
                            "mkn": "BMW",
                            "lm": "X1 xdrive28i Nb Moncton",
                            "ft": "GAS",
                            "egn": "2.0L 4",
                        }
                    }
                },
            )

        with _make_mock_client(handler) as c:
            details = fetch_copart_lot_details("77665544", client=c)
        assert details is not None
        assert details["make"] == "BMW"
        assert details["model"] == "X1 xDrive28i"

    def test_copart_salvage_and_two_word_make(self) -> None:
        url = "https://copart.com/lot/99887766/salvage-2020-mercedes-benz-c300-fl-miami-central"
        parsed = parse_auction_url(url)
        assert parsed.auction == "copart"
        assert parsed.lot_id == "99887766"
        assert parsed.title_type == "salvage"
        assert parsed.year == 2020
        assert parsed.make == "Mercedes-Benz"
        assert parsed.model == "C300"
        assert parsed.state == "FL"

    def test_iaai_lot_url(self) -> None:
        url = "https://www.iaai.com/VehicleDetail/39481234~US"
        parsed = parse_auction_url(url)
        assert parsed.auction == "iaai"
        assert parsed.lot_id == "39481234"
        assert parsed.year is None

    def test_iaai_url_with_slug(self) -> None:
        url = "https://www.iaai.com/vehicledetails/41234567-2021-bmw-x3-nj-avenel"
        parsed = parse_auction_url(url)
        assert parsed.auction == "iaai"
        assert parsed.lot_id == "41234567"
        assert parsed.year == 2021
        assert parsed.make == "BMW"
        assert parsed.model == "X3"
        assert parsed.state == "NJ"

    @pytest.mark.parametrize("bad_url", ["", "https://example.com/lot/123", "https://manheim.com/123"])
    def test_unsupported_url_raises(self, bad_url: str) -> None:
        with pytest.raises(ValueError):
            parse_auction_url(bad_url)


class TestVinDecoder:
    def test_is_vin_validation(self) -> None:
        assert is_vin("4T1G11AK5NU123456") is True
        assert is_vin("4t1g11ak5nu123456") is True
        assert is_vin("4T1G11AK5NU12345") is False  # 16 chars
        assert is_vin("4T1G11AK5NU12345O") is False  # illegal char O
        assert is_vin("https://www.copart.com/lot/1") is False

    def test_decode_hybrid_suv_with_displacement_l_fallback(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "Results": [
                        {
                            "Make": "TOYOTA",
                            "Model": "RAV4",
                            "ModelYear": "2022",
                            "DisplacementCC": "",
                            "DisplacementL": "2.5",
                            "ElectrificationLevel": "HEV (Hybrid Electric Vehicle)",
                            "FuelTypePrimary": "Gasoline",
                            "BodyClass": "Sport Utility Vehicle (SUV)/Multi-Purpose Vehicle (MPV)",
                            "VehicleType": "MULTIPURPOSE PASSENGER VEHICLE (MPV)",
                        }
                    ]
                },
            )

        with _make_mock_client(handler) as client:
            decoded = decode_vin("JTMRWRFV5ND123456", client=client)

        assert decoded.ok is True
        assert decoded.make == "Toyota"
        assert decoded.model == "RAV4"
        assert decoded.year == 2022
        assert decoded.engine_cc == 2500
        assert decoded.fuel_type == "hybrid"
        assert decoded.vehicle_size == "suv"
        assert decoded.error is None

    def test_decode_electric_vehicle(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "Results": [
                        {
                            "Make": "TESLA",
                            "Model": "Model 3",
                            "ModelYear": "2023",
                            "ElectrificationLevel": "BEV (Battery Electric Vehicle)",
                            "FuelTypePrimary": "Electric",
                            "BodyClass": "Sedan/Saloon",
                            "VehicleType": "PASSENGER CAR",
                        }
                    ]
                },
            )

        with _make_mock_client(handler) as client:
            decoded = decode_vin("5YJ3E1EA1PF123456", client=client)

        assert decoded.ok is True
        assert decoded.make == "Tesla"
        assert decoded.model == "Model 3"
        assert decoded.engine_cc == 0
        assert decoded.fuel_type == "electric"
        assert decoded.vehicle_size == "sedan"

    def test_decode_diesel_pickup(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "Results": [
                        {
                            "Make": "FORD",
                            "Model": "F-150",
                            "ModelYear": "2020",
                            "DisplacementCC": "2998.5",
                            "FuelTypePrimary": "Diesel",
                            "BodyClass": "Pickup",
                            "VehicleType": "TRUCK",
                        }
                    ]
                },
            )

        with _make_mock_client(handler) as client:
            decoded = decode_vin("1FTFW1E14LFA12345", client=client)

        assert decoded.ok is True
        assert decoded.engine_cc == 2998
        assert decoded.fuel_type == "diesel"
        assert decoded.vehicle_size == "pickup"

    def test_decode_invalid_vin_skips_http(self) -> None:
        decoded = decode_vin("SHORTVIN")
        assert decoded.ok is False
        assert decoded.error is not None

    def test_decode_timeout_returns_friendly_error(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("timeout")

        with _make_mock_client(handler) as client:
            decoded = decode_vin("4T1G11AK5NU123456", client=client)

        assert decoded.ok is False
        assert "timeout" in (decoded.error or "").lower()

    def test_decode_http_error_returns_friendly_error(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(503)

        with _make_mock_client(handler) as client:
            decoded = decode_vin("4T1G11AK5NU123456", client=client)

        assert decoded.ok is False
        assert decoded.error is not None


class TestThreeLayerSmartFill:
    def test_copart_live_lot_json_success_with_nhtsa_enrichment(self) -> None:
        copart_url = "https://www.copart.com/lot/58492013/clean-title-2022-toyota-camry-se-ga-atlanta"

        def copart_handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "data": {
                        "lotDetails": {
                            "fv": "4T1G11AK5NU123456",
                            "hb": 7650,
                            "lcy": 2022,
                            "mkn": "TOYOTA",
                            "lm": "Camry",
                            "egn": "2.5L 4",
                            "ft": "HYBRID",
                            "locState": "GA",
                            "dd": "Front End",
                            "td": "CLEAN TITLE",
                        }
                    }
                },
            )

        def nhtsa_handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "Results": [
                        {
                            "Make": "TOYOTA",
                            "Model": "Camry",
                            "ModelYear": "2022",
                            "DisplacementCC": "2487",
                            "ElectrificationLevel": "HEV",
                            "FuelTypePrimary": "Gasoline",
                            "BodyClass": "Sedan/Saloon",
                            "VehicleType": "PASSENGER CAR",
                        }
                    ]
                },
            )

        with _make_mock_client(copart_handler) as c_client, _make_mock_client(nhtsa_handler) as v_client:
            result = smart_analyze_input(copart_url, copart_client=c_client, vin_client=v_client)

        assert result["ok"] is True
        assert result["source_layer"] == "copart_live"
        f = result["fields"]
        assert f["vin"] == "4T1G11AK5NU123456"
        assert f["hammer_price_usd"] == pytest.approx(7650.0)
        assert f["engine_cc"] == 2500
        assert f["fuel_type"] == "hybrid"
        assert f["vehicle_size"] == "sedan"
        assert f["state"] == "GA"
        assert f["title_type"] == "clean"
        assert f["primary_damage"] == "Front End"
        assert f["repair_mid_usd"] == 1800
        assert result["damage_warning"] is not None

    def test_copart_403_cloudflare_falls_back_to_catalog(self) -> None:
        copart_url = "https://www.copart.com/lot/58492013/salvage-2022-toyota-camry-ga-atlanta"

        def blocked_handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(403, text="<html>Cloudflare</html>")

        with _make_mock_client(blocked_handler) as c_client:
            result = smart_analyze_input(copart_url, copart_client=c_client)

        assert result["ok"] is True
        assert result["source_layer"] == "catalog_fallback"
        f = result["fields"]
        assert f["auction"] == "copart"
        assert f["lot_id"] == "58492013"
        assert f["make"] == "Toyota"
        assert f["model"] == "Camry"
        assert f["year"] == 2022
        assert f["state"] == "GA"
        assert f["engine_cc"] == 2500
        assert f["fuel_type"] == "petrol"
        assert f["vehicle_size"] == "sedan"
        assert f["market_price_usd"] == pytest.approx(19500.0)
        assert any("მიუწვდომელია" in h for h in result["hints"])
        assert any("ფსონი" in h for h in result["hints"])

    def test_fetch_copart_lot_details_timeout_returns_none(self) -> None:
        def timeout_handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("timeout")

        with _make_mock_client(timeout_handler) as client:
            assert fetch_copart_lot_details("58492013", client=client) is None

    @pytest.mark.parametrize(
        ("text", "expected_severity", "expected_repair"),
        [
            ("Minor Dent/Scratches", "light", 800),
            ("Normal Wear & Scratch", "light", 800),
            ("Front End damage", "medium", 1800),
            ("Rear End", "medium", 1800),
            ("Left Side impact", "medium", 1800),
            ("Rollover", "severe", 3500),
            ("Water/Flood", "severe", 3500),
            ("Burn - engine compartment", "severe", 3500),
            ("All Over front and side", "severe", 3500),
        ],
    )
    def test_damage_to_repair_mapping(
        self, text: str, expected_severity: str, expected_repair: int
    ) -> None:
        assessment = estimate_repair_from_damage(text)
        assert assessment is not None
        assert assessment.severity == expected_severity
        assert assessment.suggested_repair_usd == expected_repair
        assert assessment.warning

    def test_extract_vin_from_free_text_and_damage(self) -> None:
        snippet = "Copart listing: 2022 Toyota Camry VIN 4T1G11AK5NU123456 - Water/Flood"
        assert extract_vin_from_text(snippet) == "4T1G11AK5NU123456"

        def nhtsa_handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "Results": [
                        {
                            "Make": "TOYOTA",
                            "Model": "Camry",
                            "ModelYear": "2022",
                            "DisplacementCC": "2487",
                            "FuelTypePrimary": "Gasoline",
                            "BodyClass": "Sedan/Saloon",
                            "VehicleType": "PASSENGER CAR",
                        }
                    ]
                },
            )

        with _make_mock_client(nhtsa_handler) as v_client:
            result = smart_analyze_input(snippet, vin_client=v_client)

        assert result["input_type"] == "vin"
        assert result["ok"] is True
        assert result["fields"]["vin"] == "4T1G11AK5NU123456"
        assert result["fields"]["repair_mid_usd"] == 3500
        assert result["damage_warning"] is not None
