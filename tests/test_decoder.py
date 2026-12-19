"""Unit tests for Copart/IAAI URL parsing and NHTSA VIN decoding (mocked HTTP)."""

from __future__ import annotations

import httpx
import pytest

from backend.auctions.decoder import decode_vin, is_vin, parse_auction_url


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
        assert parsed.model == "Camry Se"
        assert parsed.state == "GA"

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
