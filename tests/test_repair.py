"""Unit and API tests for the realistic Georgia vehicle repair estimator."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from backend.calculators.repair import (
    BrandTier,
    DamageType,
    estimate_repair_cost,
    resolve_brand_tier,
)
from backend.main import app

client = TestClient(app)


class TestRepairEstimator:
    @pytest.mark.parametrize(
        ("make", "expected_tier"),
        [
            ("Toyota", BrandTier.MASS_MARKET),
            ("Honda", BrandTier.MASS_MARKET),
            ("BMW", BrandTier.PREMIUM),
            ("Mercedes-Benz", BrandTier.PREMIUM),
            ("Audi", BrandTier.PREMIUM),
            ("Lexus", BrandTier.PREMIUM),
            ("Porsche", BrandTier.LUXURY),
            ("Land Rover", BrandTier.LUXURY),
            ("Tesla", BrandTier.EV),
        ],
    )
    def test_brand_tier_resolution(self, make: str, expected_tier: BrandTier) -> None:
        assert resolve_brand_tier(make) is expected_tier

    def test_toyota_vs_bmw_vs_tesla_front_end_difference(self) -> None:
        toyota = estimate_repair_cost(DamageType.FRONT_END, make="Toyota")
        tesla = estimate_repair_cost(DamageType.FRONT_END, make="Tesla", fuel_type="electric")
        bmw = estimate_repair_cost(DamageType.FRONT_END, make="BMW")
        porsche = estimate_repair_cost(DamageType.FRONT_END, make="Porsche")

        assert toyota.brand_multiplier == 1.0
        assert tesla.brand_multiplier == 1.65
        assert bmw.brand_multiplier == 1.75
        assert porsche.brand_multiplier == 2.4
        assert toyota.mid_usd < tesla.mid_usd < bmw.mid_usd < porsche.mid_usd
        assert bmw.mid_usd == pytest.approx(toyota.mid_usd * 1.75)

    def test_airbags_and_inoperable_surcharges_and_breakdown(self) -> None:
        base = estimate_repair_cost(DamageType.SIDE_IMPACT, make="BMW")
        full = estimate_repair_cost(
            DamageType.SIDE_IMPACT,
            make="BMW",
            airbags_deployed=True,
            inoperable=True,
        )
        assert full.airbags_electronics_usd == pytest.approx(800.0)
        assert full.mechanical_usd == pytest.approx(700.0)
        assert full.mid_usd == pytest.approx(base.mid_usd + 1500.0)
        assert full.mid_usd == pytest.approx(
            full.parts_usd
            + full.bodywork_paint_usd
            + full.airbags_electronics_usd
            + full.mechanical_usd
        )
        assert full.low_usd < full.mid_usd < full.high_usd

    def test_none_damage_returns_zero(self) -> None:
        res = estimate_repair_cost("none", make="Toyota")
        assert res.mid_usd == 0.0
        assert res.low_usd == 0.0
        assert res.high_usd == 0.0

    def test_calculate_api_uses_damage_estimate_for_bmw(self) -> None:
        response = client.post(
            "/api/calculate",
            json={
                "make": "BMW",
                "model": "330i",
                "auction": "copart",
                "hammer_price_usd": 10000,
                "origin_state": "NJ",
                "model_year": 2021,
                "engine_cc": 2000,
                "fuel_type": "petrol",
                "damage_type": "front_end",
                "airbags_deployed": True,
                "use_damage_estimate": True,
                "usd_to_gel_rate": 2.70,
            },
        )
        assert response.status_code == 200
        repair = response.json()["repair"]
        assert repair["breakdown"]["brand_tier"] == "premium"
        assert repair["breakdown"]["airbags_electronics_usd"] == pytest.approx(800.0)
        assert repair["mid"]["usd"] == pytest.approx(repair["breakdown"]["mid_usd"])
