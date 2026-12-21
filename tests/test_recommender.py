"""Tests for the budget-based AI car recommender and POST /api/recommend."""

from __future__ import annotations

import json

import httpx
import pytest
from fastapi.testclient import TestClient

import backend.main as main_module
from backend.calculators.import_calculator import (
    ImportCalculationRequest,
    calculate_import_cost,
)
from backend.market.recommender import (
    parse_preferences,
    recommend_cars,
    solve_max_auction_bid_usd,
)

client = TestClient(main_module.app)


class TestPreferenceParsing:
    def test_parses_georgian_hybrid_sedan_usd(self) -> None:
        prefs = parse_preferences("მინდა ეკონომიური ჰიბრიდი სედანი 10,000$-მდე 2020+")
        assert prefs["total_budget_usd"] == pytest.approx(10000.0)
        assert prefs["body_type"] == "sedan"
        assert prefs["fuel_type"] == "hybrid"
        assert prefs["min_year"] == 2020
        assert prefs["economy_preferred"] is True

    def test_parses_gel_budget_and_family_suv(self) -> None:
        prefs = parse_preferences("ოჯახის ჯიპი 40,500 ლარამდე", fx_rate=2.70)
        assert prefs["total_budget_usd"] == pytest.approx(15000.0)
        assert prefs["body_type"] == "suv"
        assert prefs["family_preferred"] is True

    def test_parses_electric_and_explicit_overrides(self) -> None:
        # Budget written explicitly in query text ALWAYS overrides slider value
        prefs = parse_preferences(
            "ელექტრომობილი 15k",
            total_budget_usd=18000.0,
            body_type="suv",
        )
        assert prefs["total_budget_usd"] == pytest.approx(15000.0)
        assert prefs["body_type"] == "suv"
        assert prefs["fuel_type"] == "electric"

        # Without a budget in query text, explicit slider value is respected
        prefs_slider = parse_preferences(
            "ელექტრომობილი",
            total_budget_usd=18000.0,
            body_type="suv",
        )
        assert prefs_slider["total_budget_usd"] == pytest.approx(18000.0)

    @pytest.mark.parametrize(
        ("query", "expected_make", "expected_model", "expected_body"),
        [
            ("მინდა ჯი კლასი იაფად", "Mercedes-Benz", "G-Class", "suv"),
            ("გელენდვაგენი 12,000$-მდე", "Mercedes-Benz", "G-Class", "suv"),
            ("პრიუსი $10,000", "Toyota", "Prius", "sedan"),
            ("ქემრი 14000$", "Toyota", "Camry", "sedan"),
            ("ბმვ X5", "BMW", "X5", "suv"),
            ("მერსო 15000$", "Mercedes-Benz", None, "any"),
            ("ტესლა 18000$", "Tesla", None, "any"),
        ],
    )
    def test_parses_georgian_slang(
        self,
        query: str,
        expected_make: str,
        expected_model: str | None,
        expected_body: str,
    ) -> None:
        prefs = parse_preferences(query)
        assert prefs["requested_make"] == expected_make
        assert prefs["requested_model"] == expected_model
        assert prefs["body_type"] == expected_body


class TestReverseBidSolver:
    def test_binary_search_stays_within_budget_and_tight(self) -> None:
        budget = 14000.0
        solved = solve_max_auction_bid_usd(
            model_year=2022,
            engine_cc=2500,
            fuel_type="hybrid",
            vehicle_size="sedan",
            origin_state="GA",
            repair_mid_usd=1500.0,
            total_budget_usd=budget,
            usd_to_gel_rate=2.70,
        )
        assert solved is not None
        max_bid, result = solved
        assert result.all_in_total.mid.usd <= budget

        # Next $50 step must exceed the budget
        higher = calculate_import_cost(
            ImportCalculationRequest(
                auction="copart",
                hammer_price_usd=max_bid + 50.0,
                origin_state="GA",
                model_year=2022,
                engine_cc=2500,
                fuel_type="hybrid",
                destination_port="poti",
                vehicle_size="sedan",
                usd_to_gel_rate=2.70,
                repair_mid_usd=1500.0,
                declaration_year=2026,
            )
        )
        assert higher.all_in_total.mid.usd > budget

    def test_returns_none_when_budget_too_low(self) -> None:
        solved = solve_max_auction_bid_usd(
            model_year=2018,
            engine_cc=3500,
            fuel_type="petrol",
            vehicle_size="suv",
            origin_state="CA",
            repair_mid_usd=2500.0,
            total_budget_usd=2000.0,
            usd_to_gel_rate=2.70,
        )
        assert solved is None


class TestRecommendCars:
    def test_recommends_hybrids_within_budget(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("GEMINI_API_KEY", "")
        result = recommend_cars(
            "ეკონომიური ჰიბრიდი $14,000-მდე",
            usd_to_gel_rate=2.70,
            use_gemini=False,
        )
        assert result["source"] == "rule_based"
        recs = result["recommendations"]
        assert len(recs) >= 1
        assert len(recs) <= 6
        for rec in recs:
            assert rec["fuel_type"] == "hybrid"
            assert rec["max_auction_bid_usd"] >= 1000.0
            assert rec["estimated_total_usd"] <= 14000.0
            assert rec["reason_ka"]

    def test_recommends_electric_models(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("GEMINI_API_KEY", "")
        result = recommend_cars(
            "ელექტრომობილი $19,000-მდე",
            usd_to_gel_rate=2.70,
            use_gemini=False,
        )
        recs = result["recommendations"]
        assert len(recs) >= 1
        assert all(r["fuel_type"] == "electric" for r in recs)

    def test_gemini_refines_reasons_when_key_set(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("GEMINI_API_KEY", "fake-key")

        def handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content.decode("utf-8"))
            prompt_text = body["contents"][0]["parts"][0]["text"]
            data_part = json.loads(prompt_text.split("\n")[-1])
            reasons = [f"შესანიშნავი არჩევანი #{i + 1}" for i in range(len(data_part))]
            return httpx.Response(
                200,
                json={
                    "candidates": [
                        {
                            "content": {
                                "parts": [
                                    {
                                        "text": json.dumps(
                                            {
                                                "advisor_reply_ka": "კარგი ბიუჯეტია 2020+ სედანისთვის.",
                                                "reasons": reasons,
                                            },
                                            ensure_ascii=False,
                                        )
                                    }
                                ]
                            }
                        }
                    ]
                },
            )

        with httpx.Client(transport=httpx.MockTransport(handler)) as client_mock:
            result = recommend_cars(
                "2020+ სედანი $13,000-მდე",
                usd_to_gel_rate=2.70,
                gemini_client=client_mock,
            )

        assert result["source"] == "gemini"
        assert "სედანისთვის" in result["advisor_reply_ka"]
        assert result["recommendations"][0]["reason_ka"].startswith("შესანიშნავი არჩევანი")

    def test_unrealistic_g_class_budget_explains_and_returns_only_suvs(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("GEMINI_API_KEY", "")
        result = recommend_cars(
            "მინდა ჯი კლასი იაფად $14,000-მდე",
            usd_to_gel_rate=2.70,
            use_gemini=False,
        )
        assert "G-Class" in result["advisor_reply_ka"]
        assert "45,000" in result["advisor_reply_ka"]
        recs = result["recommendations"]
        assert len(recs) >= 1
        # Must NEVER return sedans (like Tesla Model 3 or Prius) when user asked for G-Class
        assert all(r["vehicle_size"] == "suv" for r in recs)

    def test_api_recommend_endpoint(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("GEMINI_API_KEY", "")
        response = client.post(
            "/api/recommend",
            json={
                "query": "ოჯახის SUV $16,000-მდე",
                "usd_to_gel_rate": 2.70,
            },
        )
        assert response.status_code == 200
        data = response.json()
        assert data["parsed_preferences"]["body_type"] == "suv"
        assert data["parsed_preferences"]["total_budget_usd"] == pytest.approx(16000.0)
        assert len(data["recommendations"]) >= 1
        assert all(r["vehicle_size"] == "suv" for r in data["recommendations"])
        assert all("copart.com/lotSearchResults" in r["copart_search_url"] for r in data["recommendations"])
        assert all(
            ("myauto.ge/ka/s/iyideba-manqanebi" in r["myauto_search_url"] or "site%3Amyauto.ge" in r["myauto_search_url"])
            for r in data["recommendations"]
        )

    def test_stale_suv_petrol_filters_overridden_by_camry_query(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured_prompt: dict[str, str] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content.decode("utf-8"))
            captured_prompt["text"] = body["contents"][0]["parts"][0]["text"]
            return httpx.Response(
                200,
                json={
                    "candidates": [
                        {
                            "content": {
                                "parts": [
                                    {
                                        "text": json.dumps(
                                            {
                                                "advisor_reply_ka": "Toyota Camry რეალურად ჯდება $12,000-ში!",
                                                "reasons": ["კარგი არჩევანი"],
                                            },
                                            ensure_ascii=False,
                                        )
                                    }
                                ]
                            }
                        }
                    ]
                },
            )

        monkeypatch.setenv("GEMINI_API_KEY", "test-key")
        with httpx.Client(transport=httpx.MockTransport(handler)) as mock_client:
            result = recommend_cars(
                "მინდა ქემრი იაფად",
                total_budget_usd=12000.0,
                body_type="suv",
                fuel_type="petrol",
                usd_to_gel_rate=2.70,
                gemini_client=mock_client,
            )

        assert result["parsed_preferences"]["body_type"] == "sedan"
        assert result["parsed_preferences"]["fuel_type"] == "any"
        recs = result["recommendations"]
        assert len(recs) >= 1
        first = recs[0]
        assert first["make"] == "Toyota"
        assert first["model"] == "Camry"
        assert first["max_auction_bid_usd"] >= 1000.0
        assert "copart.com/lotSearchResults" in first["copart_search_url"]
        assert "mansNModels=41.1089" in first["myauto_search_url"]
        assert "რეალურად ჯდება ბიუჯეტში" in captured_prompt["text"]
        assert "Camry" in captured_prompt["text"]

    @pytest.mark.parametrize(
        ("query", "expected_usd"),
        [
            ("10 000 დოლარამდე", 10000.0),
            ("10,000$", 10000.0),
            ("10.000 დოლარი", 10000.0),
            ("10k სედანი", 10000.0),
            ("10კ ჰიბრიდი", 10000.0),
            ("8-10 ათასი", 10000.0),
            ("25 000 ლარამდე", round(25000.0 / 2.59, 0)),
            ("25000 ₾", round(25000.0 / 2.59, 0)),
            ("25 ათას ლარამდე", round(25000.0 / 2.59, 0)),
        ],
    )
    def test_advanced_georgian_budget_parsing_overrides_slider(
        self, query: str, expected_usd: float
    ) -> None:
        prefs = parse_preferences(query, fx_rate=2.59, total_budget_usd=18000.0)
        assert prefs["total_budget_usd"] == pytest.approx(expected_usd)

    def test_low_budget_returns_closest_alternatives_and_min_budget(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("GEMINI_API_KEY", "")
        result = recommend_cars(
            "ელექტრომობილი 4000 დოლარამდე",
            usd_to_gel_rate=2.59,
            use_gemini=False,
        )
        assert result["parsed_budget_usd"] == pytest.approx(4000.0)
        assert result["recommendations"] == []
        alts = result["closest_alternatives"]
        assert 1 <= len(alts) <= 3
        assert result["min_realistic_budget_usd"] is not None
        assert result["min_realistic_budget_usd"] > 4000.0
        for alt in alts:
            assert alt["fuel_type"] == "electric"
            assert alt["over_budget_usd"] > 0


class TestModelReliability:
    def test_reliability_module_profiles_and_fallbacks(self) -> None:
        from backend.market.reliability import get_model_reliability

        prius = get_model_reliability("Toyota", "Prius")
        assert prius["matched_scope"] == "model"
        assert prius["reliability_score"] == "მაღალი"
        assert any("ბატარე" in x for x in prius["known_issues"])

        nissan = get_model_reliability("Nissan", "Rogue")
        assert nissan["reliability_score"] == "ყურადღება საჭიროა"
        assert any("CVT" in x for x in nissan["known_issues"])

        bmw = get_model_reliability("BMW", "328i")
        assert any("N20" in x for x in bmw["known_issues"])

        brand_fb = get_model_reliability("Hyundai", "SomeNewModel")
        assert brand_fb["matched_scope"] == "brand"
        assert brand_fb["pre_buy_check"]

        general_fb = get_model_reliability("UnknownMake", "UnknownModel")
        assert general_fb["matched_scope"] == "general"

    def test_calculate_and_max_bid_include_reliability(self) -> None:
        calc_res = client.post(
            "/api/calculate",
            json={
                "make": "Toyota",
                "model": "Prius",
                "auction": "copart",
                "hammer_price_usd": 6500,
                "origin_state": "GA",
                "model_year": 2021,
                "engine_cc": 1800,
                "fuel_type": "hybrid",
                "usd_to_gel_rate": 2.59,
            },
        )
        assert calc_res.status_code == 200
        rel = calc_res.json()["reliability"]
        assert rel["reliability_score"] == "მაღალი"
        assert len(rel["known_issues"]) >= 2

        mb_res = client.post(
            "/api/max-bid",
            json={
                "target_total_budget_usd": 14000,
                "make": "Honda",
                "model": "Civic",
                "auction": "copart",
                "origin_state": "GA",
                "model_year": 2021,
                "engine_cc": 1500,
                "fuel_type": "petrol",
                "usd_to_gel_rate": 2.59,
            },
        )
        assert mb_res.status_code == 200
        mb_calc = mb_res.json()["calculation"]
        assert mb_calc["reliability"]["matched_scope"] == "model"
        assert any("1.5T" in x for x in mb_calc["reliability"]["known_issues"])

    def test_petrol_filters_out_hybrid_and_cablegate_issues(self) -> None:
        from backend.market.reliability import get_model_reliability

        rav4_petrol = get_model_reliability("Toyota", "RAV4", fuel_type="petrol")
        assert all("cablegate" not in x.lower() and "ჰიბრიდ" not in x.lower() for x in rav4_petrol["known_issues"])

        rav4_hybrid = get_model_reliability("Toyota", "RAV4", fuel_type="hybrid")
        assert any("cablegate" in x.lower() for x in rav4_hybrid["known_issues"])

        camry_petrol = get_model_reliability("Toyota", "Camry", fuel_type="petrol")
        assert all("ბატარე" not in x.lower() and "ჰიბრიდ" not in x.lower() for x in camry_petrol["known_issues"])

        camry_hybrid = get_model_reliability("Toyota", "Camry", fuel_type="hybrid")
        assert any("ბატარე" in x.lower() for x in camry_hybrid["known_issues"])
