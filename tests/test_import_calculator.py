"""Unit tests for the AUTO DEAL CHECK MVP import calculator modules."""

from __future__ import annotations

import json
import math

import pytest

from backend.auctions.fees import (
    DEFAULT_COPART_SCHEDULE,
    AuctionHouse,
    FeeTier,
    calculate_auction_fees,
)
from backend.calculators.import_calculator import (
    CalculatorConfig,
    ImportCalculationRequest,
    calculate_import_cost,
)
from backend.customs.georgia import (
    FuelType,
    GeorgiaCustomsConfig,
    calculate_georgia_customs,
)
from backend.shipping.rates import (
    DEFAULT_SHIPPING_CONFIG,
    DestinationPort,
    USPort,
    VehicleSize,
    calculate_shipping_cost,
)


class TestAuctionFees:
    def test_copart_fixed_tier_breakdown(self) -> None:
        fees = calculate_auction_fees("Copart", 5000.0, broker_fee_usd=250.0, storage_fee_usd=40.0)
        assert fees.auction is AuctionHouse.COPART
        assert fees.buyer_fee_usd == 625.0
        assert fees.internet_bid_fee_usd == 99.0
        assert fees.gate_fee_usd == DEFAULT_COPART_SCHEDULE.gate_fee_usd
        assert fees.broker_fee_usd == 250.0
        assert fees.storage_fee_usd == 40.0
        expected_total = (
            625.0
            + 99.0
            + DEFAULT_COPART_SCHEDULE.gate_fee_usd
            + DEFAULT_COPART_SCHEDULE.environmental_fee_usd
            + DEFAULT_COPART_SCHEDULE.title_handling_fee_usd
            + 250.0
            + 40.0
        )
        assert fees.total_usd == pytest.approx(expected_total)
        assert fees.total_with_hammer_usd == pytest.approx(5000.0 + expected_total)

    def test_iaai_percentage_tier_above_15000(self) -> None:
        fees = calculate_auction_fees(AuctionHouse.IAAI, 20000.0)
        assert fees.auction is AuctionHouse.IAAI
        assert fees.buyer_fee_usd == pytest.approx(20000.0 * 0.0625)
        assert fees.internet_bid_fee_usd == 139.0
        assert fees.gate_fee_usd == 95.0
        assert fees.environmental_fee_usd == 15.0
        assert fees.title_handling_fee_usd == 20.0

    def test_copart_and_iaai_produce_different_fees(self) -> None:
        copart = calculate_auction_fees(AuctionHouse.COPART, 8500.0)
        iaai = calculate_auction_fees(AuctionHouse.IAAI, 8500.0)
        assert copart.total_usd != iaai.total_usd

    @pytest.mark.parametrize("bad_price", [0.0, -500.0, math.nan, math.inf])
    def test_invalid_hammer_price_raises(self, bad_price: float) -> None:
        with pytest.raises(ValueError):
            calculate_auction_fees("copart", bad_price)

    def test_unknown_auction_raises(self) -> None:
        with pytest.raises(ValueError, match="Unsupported auction house"):
            calculate_auction_fees("manheim", 5000.0)

    def test_invalid_fee_tier_raises(self) -> None:
        with pytest.raises(ValueError):
            FeeTier(max_price=100.0, fixed_fee=10.0, percent_rate=0.05)
        with pytest.raises(ValueError):
            FeeTier(max_price=100.0)


class TestShippingRates:
    @pytest.mark.parametrize(
        ("state", "expected_port"),
        [
            ("ga", USPort.SAVANNAH),
            ("NY", USPort.NEW_YORK),
            ("tx", USPort.HOUSTON),
            ("CA", USPort.LOS_ANGELES),
        ],
    )
    def test_state_maps_to_expected_exit_port(self, state: str, expected_port: USPort) -> None:
        shipping = calculate_shipping_cost(state, destination_port=DestinationPort.POTI)
        assert shipping.us_exit_port is expected_port
        assert not shipping.is_fallback_state
        assert shipping.total_low_usd <= shipping.total_mid_usd <= shipping.total_high_usd

    def test_west_coast_more_expensive_than_east_coast(self) -> None:
        ga = calculate_shipping_cost("GA", destination_port=DestinationPort.POTI)
        ca = calculate_shipping_cost("CA", destination_port=DestinationPort.POTI)
        assert ca.total_mid_usd > ga.total_mid_usd

    def test_batumi_vs_poti_port_fees(self) -> None:
        poti = calculate_shipping_cost("NJ", destination_port="poti")
        batumi = calculate_shipping_cost("NJ", destination_port="batumi")
        assert batumi.destination_port is DestinationPort.BATUMI
        assert batumi.total_mid_usd > poti.total_mid_usd

    def test_surcharges_and_local_delivery(self) -> None:
        base = calculate_shipping_cost("FL", vehicle_size=VehicleSize.SEDAN, is_operable=True)
        heavy = calculate_shipping_cost(
            "FL",
            vehicle_size="pickup",
            is_operable=False,
            local_delivery_usd=120.0,
        )
        expected_delta = (
            DEFAULT_SHIPPING_CONFIG.vehicle_size_surcharge_usd[VehicleSize.PICKUP]
            + DEFAULT_SHIPPING_CONFIG.inoperable_surcharge_usd
            + 120.0
        )
        assert heavy.total_mid_usd - base.total_mid_usd == pytest.approx(expected_delta)

    def test_unknown_state_uses_fallback(self) -> None:
        shipping = calculate_shipping_cost("AK")
        assert shipping.is_fallback_state is True
        assert shipping.origin_state == "AK"
        assert shipping.total_low_usd <= shipping.total_mid_usd <= shipping.total_high_usd

    def test_empty_state_and_bad_port_raise(self) -> None:
        with pytest.raises(ValueError):
            calculate_shipping_cost("   ")
        with pytest.raises(ValueError):
            calculate_shipping_cost("GA", destination_port="istanbul")


class TestGeorgiaCustoms:
    def test_petrol_vehicle_calculation(self) -> None:
        customs = calculate_georgia_customs(
            model_year=2020,
            engine_cc=2500,
            fuel_type=FuelType.PETROL,
            usd_to_gel_rate=2.70,
            reference_year=2026,
        )
        # Age = 6 -> rate 0.80 GEL/cc -> excise = 2000.0 GEL
        # Import duty = 2500 * (0.05 + 6 * 0.0025) = 162.50 GEL
        assert customs.vehicle_age_years == 6
        assert customs.excise_gel == pytest.approx(2000.0)
        assert customs.import_duty_gel == pytest.approx(162.5)
        expected_total_gel = 2000.0 + 162.5 + 150.0 + 20.0 + 202.0
        assert customs.total_gel == pytest.approx(expected_total_gel)
        assert customs.total_usd == pytest.approx(round(expected_total_gel / 2.70, 2))

    def test_hybrid_discount_applies_up_to_age_six_only(self) -> None:
        young_hybrid = calculate_georgia_customs(
            model_year=2021, engine_cc=2000, fuel_type="hybrid", usd_to_gel_rate=2.70, reference_year=2026
        )
        young_petrol = calculate_georgia_customs(
            model_year=2021, engine_cc=2000, fuel_type="petrol", usd_to_gel_rate=2.70, reference_year=2026
        )
        assert young_hybrid.excise_gel == pytest.approx(young_petrol.excise_gel * 0.40)

        old_hybrid = calculate_georgia_customs(
            model_year=2018, engine_cc=2000, fuel_type="hybrid", usd_to_gel_rate=2.70, reference_year=2026
        )
        old_petrol = calculate_georgia_customs(
            model_year=2018, engine_cc=2000, fuel_type="petrol", usd_to_gel_rate=2.70, reference_year=2026
        )
        assert old_hybrid.excise_gel == pytest.approx(old_petrol.excise_gel)

    def test_electric_vehicle_exempt_and_zero_cc_allowed(self) -> None:
        ev = calculate_georgia_customs(
            model_year=2023, engine_cc=0, fuel_type=FuelType.ELECTRIC, usd_to_gel_rate=2.70, reference_year=2026
        )
        assert ev.excise_gel == 0.0
        assert ev.import_duty_gel == 0.0
        assert ev.total_gel == pytest.approx(150.0 + 20.0 + 202.0)

    def test_diesel_and_right_hand_drive_multiplier(self) -> None:
        cfg = GeorgiaCustomsConfig(diesel_excise_multiplier=1.1)
        lhd = calculate_georgia_customs(
            model_year=2019,
            engine_cc=2000,
            fuel_type=FuelType.DIESEL,
            usd_to_gel_rate=2.70,
            reference_year=2026,
            config=cfg,
        )
        rhd = calculate_georgia_customs(
            model_year=2019,
            engine_cc=2000,
            fuel_type=FuelType.DIESEL,
            usd_to_gel_rate=2.70,
            reference_year=2026,
            is_right_hand_drive=True,
            config=cfg,
        )
        assert rhd.excise_gel == pytest.approx(lhd.excise_gel * 3.0)

    def test_old_car_and_next_year_model_clamping(self) -> None:
        very_old = calculate_georgia_customs(
            model_year=1995, engine_cc=3000, fuel_type="petrol", usd_to_gel_rate=2.70, reference_year=2026
        )
        assert very_old.excise_rate_per_cc_gel == 2.40

        next_year = calculate_georgia_customs(
            model_year=2027, engine_cc=2000, fuel_type="petrol", usd_to_gel_rate=2.70, reference_year=2026
        )
        assert next_year.vehicle_age_years == 0
        assert next_year.excise_rate_per_cc_gel == 1.50

    def test_validation_errors(self) -> None:
        with pytest.raises(ValueError, match="engine_cc must be positive"):
            calculate_georgia_customs(2020, 0, "petrol", 2.70, reference_year=2026)
        with pytest.raises(ValueError, match="model_year"):
            calculate_georgia_customs(1890, 2000, "petrol", 2.70, reference_year=2026)
        with pytest.raises(ValueError, match="usd_to_gel_rate"):
            calculate_georgia_customs(2020, 2000, "petrol", 0.0, reference_year=2026)


class TestImportCalculator:
    def test_full_copart_calculation_with_separate_repair_block(self) -> None:
        request = ImportCalculationRequest(
            auction=AuctionHouse.COPART,
            hammer_price_usd=8000.0,
            origin_state="GA",
            model_year=2020,
            engine_cc=2500,
            fuel_type=FuelType.PETROL,
            destination_port=DestinationPort.POTI,
            usd_to_gel_rate=2.80,
            broker_fee_usd=300.0,
            repair_low_usd=1000.0,
            repair_mid_usd=1500.0,
            repair_high_usd=2200.0,
            repair_notes="Front bumper and fender",
            reference_year=2026,
        )
        result = calculate_import_cost(request)

        assert result.usd_to_gel_rate == 2.80
        assert result.hammer_price.usd == 8000.0
        assert result.hammer_price.gel == pytest.approx(8000.0 * 2.80)

        # Low <= Mid <= High invariants
        assert result.landed_total.low.usd <= result.landed_total.mid.usd <= result.landed_total.high.usd
        assert result.all_in_total.low.usd <= result.all_in_total.mid.usd <= result.all_in_total.high.usd
        assert result.landed_total.low.gel <= result.landed_total.mid.gel <= result.landed_total.high.gel

        # Repair block is isolated from landed_total and added cleanly in all_in_total
        assert result.repair.low.usd == 1000.0
        assert result.repair.mid.usd == 1500.0
        assert result.repair.high.usd == 2200.0
        assert result.repair.notes == "Front bumper and fender"

        assert result.all_in_total.low.usd == pytest.approx(result.landed_total.low.usd + 1000.0)
        assert result.all_in_total.mid.usd == pytest.approx(result.landed_total.mid.usd + 1500.0)
        assert result.all_in_total.high.usd == pytest.approx(result.landed_total.high.usd + 2200.0)

        # Landed mid equals exact sum of components
        expected_mid_usd = (
            result.hammer_price.usd
            + result.auction_fees_total.usd
            + result.shipping_total.mid.usd
            + result.customs_total.usd
        )
        assert result.landed_total.mid.usd == pytest.approx(expected_mid_usd)

        # JSON-serializable output
        payload = result.to_dict()
        dumped = json.dumps(payload)
        assert "copart" in dumped
        assert "repair" in payload

    def test_iaai_auto_repair_spread_and_fallback_warning(self) -> None:
        cfg = CalculatorConfig(default_usd_to_gel_rate=2.75, default_broker_fee_usd=200.0, repair_spread_pct=0.25)
        request = ImportCalculationRequest(
            auction="iaai",
            hammer_price_usd=12000.0,
            origin_state="ZZ",  # triggers fallback inland rate + warning
            model_year=2022,
            engine_cc=2000,
            fuel_type="hybrid",
            destination_port="batumi",
            vehicle_size="suv",
            repair_mid_usd=2000.0,
            reference_year=2026,
        )
        result = calculate_import_cost(request, config=cfg)
        assert result.auction_fees.broker_fee_usd == 200.0
        assert result.repair.low.usd == pytest.approx(1500.0)
        assert result.repair.mid.usd == pytest.approx(2000.0)
        assert result.repair.high.usd == pytest.approx(2500.0)
        assert any("fallback" in w.lower() for w in result.warnings)

    def test_zero_repair_keeps_landed_equal_to_all_in(self) -> None:
        request = ImportCalculationRequest(
            auction="copart",
            hammer_price_usd=6000.0,
            origin_state="TX",
            model_year=2023,
            engine_cc=0,
            fuel_type="electric",
            reference_year=2026,
        )
        result = calculate_import_cost(request)
        assert result.repair.low.usd == 0.0
        assert result.repair.mid.usd == 0.0
        assert result.repair.high.usd == 0.0
        assert result.all_in_total == result.landed_total

    def test_invalid_repair_range_raises(self) -> None:
        request = ImportCalculationRequest(
            auction="copart",
            hammer_price_usd=6000.0,
            origin_state="GA",
            model_year=2020,
            engine_cc=2000,
            fuel_type="petrol",
            repair_low_usd=2000.0,
            repair_mid_usd=1500.0,
            repair_high_usd=2500.0,
            reference_year=2026,
        )
        with pytest.raises(ValueError, match="low <= mid <= high"):
            calculate_import_cost(request)
