"""Unit tests for the AUTO DEAL CHECK MVP import calculator modules."""

from __future__ import annotations

import json
import math

import pytest

from backend.auctions.fees import (
    DEFAULT_COPART_SCHEDULE,
    DEFAULT_IAAI_SCHEDULE,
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
    def test_copart_2026_salvage_and_clean_title_breakdown(self) -> None:
        fees = calculate_auction_fees("Copart", 5000.0, broker_fee_usd=250.0, storage_fee_usd=40.0)
        assert fees.auction is AuctionHouse.COPART
        assert fees.buyer_fee_usd == 775.0
        assert fees.internet_bid_fee_usd == 125.0
        assert fees.gate_fee_usd == 95.0
        assert fees.environmental_fee_usd == 15.0
        assert fees.title_handling_fee_usd == 20.0
        assert fees.broker_fee_usd == 250.0
        assert fees.storage_fee_usd == 40.0
        expected_total = 775.0 + 125.0 + 95.0 + 15.0 + 20.0 + 250.0 + 40.0
        assert fees.total_usd == pytest.approx(expected_total)
        assert fees.total_with_hammer_usd == pytest.approx(5000.0 + expected_total)

        clean = calculate_auction_fees("copart", 5000.0, is_clean_title=True)
        assert clean.gate_fee_usd == 79.0
        assert DEFAULT_COPART_SCHEDULE.clean_title_gate_fee_usd == 79.0

    @pytest.mark.parametrize(
        ("price", "expected_buyer_fee", "expected_bid_fee"),
        [
            (49.99, 25.0, 0.0),
            (50.0, 45.0, 0.0),
            (100.0, 80.0, 50.0),
            (325.0, 137.50, 50.0),
            (950.0, 320.0, 65.0),
            (1250.0, 395.0, 85.0),
            (1750.0, 485.0, 95.0),
            (2500.0, 610.0, 110.0),
            (4999.99, 750.0, 125.0),
            (7499.99, 880.0, 145.0),
            (8000.0, 925.0, 160.0),
            (12000.0, 1000.0, 160.0),
            (20000.0, 1500.0, 160.0),
        ],
    )
    def test_copart_2026_buyer_and_internet_bid_tiers(
        self, price: float, expected_buyer_fee: float, expected_bid_fee: float
    ) -> None:
        fees = calculate_auction_fees(AuctionHouse.COPART, price)
        assert fees.buyer_fee_usd == pytest.approx(expected_buyer_fee)
        assert fees.internet_bid_fee_usd == pytest.approx(expected_bid_fee)

    def test_iaai_2026_percentage_tier_and_flat_fees(self) -> None:
        fees = calculate_auction_fees(AuctionHouse.IAAI, 20000.0)
        assert fees.auction is AuctionHouse.IAAI
        assert fees.buyer_fee_usd == pytest.approx(20000.0 * 0.075)
        assert fees.gate_fee_usd == DEFAULT_IAAI_SCHEDULE.gate_fee_usd == 105.0
        assert fees.environmental_fee_usd == 15.0
        assert fees.title_handling_fee_usd == 20.0

    def test_copart_and_iaai_produce_different_fees(self) -> None:
        copart = calculate_auction_fees(AuctionHouse.COPART, 8500.0)
        iaai = calculate_auction_fees(AuctionHouse.IAAI, 8500.0)
        assert copart.buyer_fee_usd == iaai.buyer_fee_usd == 945.0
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


class TestGeorgiaCustoms2026:
    def test_petrol_20l_2022_lhd(self) -> None:
        customs = calculate_georgia_customs(
            model_year=2022,
            engine_cc=2000,
            fuel_type=FuelType.PETROL,
            usd_to_gel_rate=2.70,
            declaration_year=2026,
        )
        assert customs.vehicle_age_years == 4
        assert customs.excise_gel == pytest.approx(3000.0)
        assert customs.import_duty_gel == pytest.approx(120.0)
        assert customs.vat_gel == 0.0
        assert customs.tax_total_gel == pytest.approx(3120.0)
        assert customs.clearance_fees_total_gel == pytest.approx(480.0)
        assert customs.total_gel == pytest.approx(3600.0)
        assert customs.total_usd == pytest.approx(round(3600.0 / 2.70, 2))

    def test_petrol_20l_2019_lhd(self) -> None:
        customs = calculate_georgia_customs(
            model_year=2019,
            engine_cc=2000,
            fuel_type=FuelType.PETROL,
            usd_to_gel_rate=2.70,
            declaration_year=2026,
        )
        assert customs.vehicle_age_years == 7
        assert customs.excise_gel == pytest.approx(9000.0)
        assert customs.import_duty_gel == pytest.approx(135.0)
        assert customs.tax_total_gel == pytest.approx(9135.0)
        assert customs.clearance_fees_total_gel == pytest.approx(480.0)
        assert customs.total_gel == pytest.approx(9615.0)

    def test_hybrid_18l_2022_lhd(self) -> None:
        customs = calculate_georgia_customs(
            model_year=2022,
            engine_cc=1800,
            fuel_type=FuelType.HYBRID,
            usd_to_gel_rate=2.70,
            declaration_year=2026,
        )
        assert customs.vehicle_age_years == 4
        assert customs.excise_gel == pytest.approx(1080.0)
        assert customs.import_duty_gel == pytest.approx(108.0)
        assert customs.tax_total_gel == pytest.approx(1188.0)
        assert customs.clearance_fees_total_gel == pytest.approx(480.0)
        assert customs.total_gel == pytest.approx(1668.0)

    def test_hybrid_18l_2018_lhd(self) -> None:
        customs = calculate_georgia_customs(
            model_year=2018,
            engine_cc=1800,
            fuel_type=FuelType.HYBRID,
            usd_to_gel_rate=2.70,
            declaration_year=2026,
        )
        assert customs.vehicle_age_years == 8
        assert customs.excise_gel == pytest.approx(8100.0)
        assert customs.import_duty_gel == pytest.approx(126.0)
        assert customs.tax_total_gel == pytest.approx(8226.0)
        assert customs.clearance_fees_total_gel == pytest.approx(480.0)
        assert customs.total_gel == pytest.approx(8706.0)

    def test_electric_lhd_and_rhd(self) -> None:
        ev_lhd = calculate_georgia_customs(
            model_year=2023,
            engine_cc=0,
            fuel_type=FuelType.ELECTRIC,
            usd_to_gel_rate=2.70,
            declaration_year=2026,
        )
        assert ev_lhd.excise_gel == 0.0
        assert ev_lhd.import_duty_gel == 0.0
        assert ev_lhd.tax_total_gel == 0.0
        assert ev_lhd.clearance_fees_total_gel == pytest.approx(480.0)
        assert ev_lhd.total_gel == pytest.approx(480.0)

        ev_rhd = calculate_georgia_customs(
            model_year=2023,
            engine_cc=0,
            fuel_type=FuelType.ELECTRIC,
            usd_to_gel_rate=2.70,
            is_right_hand_drive=True,
            declaration_year=2026,
        )
        assert ev_rhd.excise_gel == pytest.approx(3000.0)
        assert ev_rhd.import_duty_gel == 0.0
        assert ev_rhd.tax_total_gel == pytest.approx(3000.0)
        assert ev_rhd.total_gel == pytest.approx(3480.0)

    def test_rhd_and_converted_steering_use_3x_standard_rate(self) -> None:
        # Age <= 6: hybrid RHD loses discount and pays standard 1.50 * 3 = 4.50 GEL/cc
        young_rhd_hybrid = calculate_georgia_customs(
            model_year=2022,
            engine_cc=2000,
            fuel_type="hybrid",
            usd_to_gel_rate=2.70,
            is_right_hand_drive=True,
            declaration_year=2026,
        )
        assert young_rhd_hybrid.excise_gel == pytest.approx(2000 * 4.50)

        # Age > 6: converted steering pays standard 4.50 * 3 = 13.50 GEL/cc
        old_converted = calculate_georgia_customs(
            model_year=2018,
            engine_cc=2000,
            fuel_type="petrol",
            usd_to_gel_rate=2.70,
            is_converted_steering=True,
            declaration_year=2026,
        )
        assert old_converted.excise_gel == pytest.approx(2000 * 13.50)

    def test_diesel_multiplier_and_clearance_fee_breakdown(self) -> None:
        cfg = GeorgiaCustomsConfig(diesel_excise_multiplier=1.1)
        diesel = calculate_georgia_customs(
            model_year=2020,
            engine_cc=2000,
            fuel_type=FuelType.DIESEL,
            usd_to_gel_rate=2.70,
            declaration_year=2026,
            config=cfg,
        )
        # Age = 6 <= 6 -> base 1.50 * 1.1 = 1.65 GEL/cc
        assert diesel.excise_gel == pytest.approx(2000 * 1.65)
        assert (
            diesel.customs_clearance_fee_gel
            + diesel.declaration_fee_gel
            + diesel.inspection_act_fee_gel
            + diesel.expert_act_fee_gel
            + diesel.transit_plates_fee_gel
            + diesel.registration_certificate_gel
            + diesel.license_plates_gel
        ) == pytest.approx(480.0)

    def test_next_year_model_clamps_age_to_zero(self) -> None:
        next_year = calculate_georgia_customs(
            model_year=2027,
            engine_cc=2000,
            fuel_type="petrol",
            usd_to_gel_rate=2.70,
            declaration_year=2026,
        )
        assert next_year.vehicle_age_years == 0
        assert next_year.excise_rate_per_cc_gel == 1.50

    def test_validation_errors(self) -> None:
        with pytest.raises(ValueError, match="engine_cc must be positive"):
            calculate_georgia_customs(2020, 0, "petrol", 2.70, declaration_year=2026)
        with pytest.raises(ValueError, match="model_year"):
            calculate_georgia_customs(1890, 2000, "petrol", 2.70, declaration_year=2026)
        with pytest.raises(ValueError, match="usd_to_gel_rate"):
            calculate_georgia_customs(2020, 2000, "petrol", 0.0, declaration_year=2026)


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
            declaration_year=2026,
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
            declaration_year=2026,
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
            declaration_year=2026,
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
            declaration_year=2026,
        )
        with pytest.raises(ValueError, match="low <= mid <= high"):
            calculate_import_cost(request)
