"""Tests for the AI Deal Advisor module and POST /api/ai-review endpoint."""

from __future__ import annotations

import base64
import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

import backend.main as main_module
from backend.ai.advisor import (
    AIPLATFORM_GEMINI_API_URL,
    analyze_deal,
    check_gemini_status,
    load_dotenv_file,
    normalize_images,
    post_gemini_generate_content,
)

client = TestClient(main_module.app)

_SAMPLE_B64 = base64.b64encode(b"fake-image-bytes").decode("ascii")


def _sample_calc_and_market(
    *,
    age: int = 4,
    fuel: str = "hybrid",
    is_rhd: bool = False,
    is_converted: bool = False,
    repair_mid: float = 1500.0,
    verdict: str = "great_deal",
    savings_usd: float = 2500.0,
    savings_pct: float = 14.0,
    fallback_state: bool = False,
) -> tuple[dict, dict]:
    calc = {
        "hammer_price": {"usd": 9000.0, "gel": 24300.0},
        "auction_fees_total": {"usd": 1100.0, "gel": 2970.0},
        "shipping_total": {"mid": {"usd": 1800.0, "gel": 4860.0}},
        "shipping": {"is_fallback_state": fallback_state},
        "customs_total": {"usd": 650.0, "gel": 1755.0},
        "customs": {
            "vehicle_age_years": age,
            "fuel_type": fuel,
            "excise_gel": 1200.0,
            "import_duty_gel": 108.0,
            "clearance_fees_total_gel": 480.0,
            "is_right_hand_drive": is_rhd,
            "is_converted_steering": is_converted,
        },
        "landed_total": {"mid": {"usd": 12550.0, "gel": 33885.0}},
        "repair": {"mid": {"usd": repair_mid, "gel": repair_mid * 2.7}},
        "all_in_total": {"mid": {"usd": 12550.0 + repair_mid, "gel": (12550.0 + repair_mid) * 2.7}},
    }
    market = {
        "verdict": verdict,
        "market_median_usd": 16550.0,
        "savings_usd": savings_usd,
        "savings_pct": savings_pct,
    }
    return calc, market


def _gemini_json_response(payload: dict) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "candidates": [
                {
                    "content": {
                        "parts": [{"text": json.dumps(payload, ensure_ascii=False)}]
                    }
                }
            ]
        },
    )


class TestDotenvAndImages:
    def test_load_dotenv_respects_existing_env(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        env_file = tmp_path / ".env"
        env_file.write_text(
            '# comment line\nGEMINI_API_KEY="from-file"\nGEMINI_MODEL=gemini-2.5-flash\n',
            encoding="utf-8",
        )
        monkeypatch.setenv("GEMINI_API_KEY", "already-set")
        monkeypatch.delenv("GEMINI_MODEL", raising=False)

        load_dotenv_file(env_file)

        import os

        assert os.environ["GEMINI_API_KEY"] == "already-set"
        assert os.environ["GEMINI_MODEL"] == "gemini-2.5-flash"

    def test_load_dotenv_strips_utf8_bom(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        env_file = tmp_path / ".env"
        env_file.write_bytes(b"\xef\xbb\xbfGEMINI_API_KEY=bom-safe-key\n")
        monkeypatch.delenv("GEMINI_API_KEY", raising=False)

        load_dotenv_file(env_file)

        import os

        assert os.environ["GEMINI_API_KEY"] == "bom-safe-key"

    def test_normalize_images_strips_data_url_and_validates_limits(self) -> None:
        normalized = normalize_images(
            [{"data_base64": f"data:image/png;base64,{_SAMPLE_B64}", "mime_type": "image/png"}]
        )
        assert normalized == [{"mime_type": "image/png", "data": _SAMPLE_B64}]

        with pytest.raises(ValueError, match="მაქსიმუმ 3"):
            normalize_images([{"data_base64": _SAMPLE_B64, "mime_type": "image/jpeg"}] * 4)

        with pytest.raises(ValueError, match="JPEG, PNG"):
            normalize_images([{"data_base64": _SAMPLE_B64, "mime_type": "image/gif"}])


class TestRuleBasedAdvisor:
    def test_low_risk_clean_lhd_ev_great_deal(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("GEMINI_API_KEY", "")
        calc, market = _sample_calc_and_market(
            age=3, fuel="electric", repair_mid=800.0, verdict="great_deal"
        )
        car = {"is_clean_title": True, "is_operable": True, "fuel_type": "electric"}

        result = analyze_deal(car, calc, market, listing_notes="Minor Dent/Scratches")

        assert result["source"] == "rule_based"
        assert result["risk_level"] == "low"
        assert 2 <= len(result["pros"]) <= 3
        assert 2 <= len(result["risks"]) <= 4
        assert len(result["checklist"]) == 3
        assert result["photo_notes"] is None

    def test_high_risk_old_rhd_inoperable_flood_vehicle(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("GEMINI_API_KEY", "")
        calc, market = _sample_calc_and_market(
            age=8, fuel="hybrid", is_rhd=True, repair_mid=4000.0, verdict="overpriced", savings_usd=-500.0, savings_pct=-3.0
        )
        car = {"is_clean_title": False, "is_operable": False, "fuel_type": "hybrid"}

        result = analyze_deal(car, calc, market, listing_notes="Water/Flood damage")

        assert result["source"] == "rule_based"
        assert result["risk_level"] == "high"
        risks_joined = " ".join(result["risks"])
        assert "3×" in risks_joined
        assert "მარჯვენა" in risks_joined or "საჭე" in risks_joined
        assert "არამუშა" in risks_joined
        assert "ჰიბრიდ" in risks_joined or "მძიმე" in risks_joined

    def test_rule_based_with_images_adds_preliminary_photo_note(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("GEMINI_API_KEY", "")
        calc, market = _sample_calc_and_market()
        result = analyze_deal(
            {"is_clean_title": True, "is_operable": True},
            calc,
            market,
            images=[{"data_base64": _SAMPLE_B64, "mime_type": "image/jpeg"}],
        )
        assert result["source"] == "rule_based"
        assert result["photo_notes"] is not None
        assert "წინასწარ" in result["photo_notes"]

    def test_heavy_customs_or_over_6_years_never_low_risk(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("GEMINI_API_KEY", "")
        # Even with clean title + operable + great_deal, age > 6 forces >= medium
        calc_old, market = _sample_calc_and_market(
            age=7, fuel="petrol", repair_mid=0.0, verdict="great_deal"
        )
        res_old = analyze_deal(
            {"is_clean_title": True, "is_operable": True, "fuel_type": "petrol"},
            calc_old,
            market,
        )
        assert res_old["risk_level"] in {"medium", "high"}

        # Young car with customs >= 30% of landed cost also forces >= medium
        calc_heavy, _ = _sample_calc_and_market(
            age=4, fuel="petrol", repair_mid=0.0, verdict="great_deal"
        )
        calc_heavy["customs_total"]["usd"] = 4500.0
        calc_heavy["landed_total"]["mid"]["usd"] = 12000.0
        res_heavy = analyze_deal(
            {"is_clean_title": True, "is_operable": True, "fuel_type": "petrol"},
            calc_heavy,
            market,
        )
        assert res_heavy["risk_level"] in {"medium", "high"}
        assert any("განბაჟება" in r for r in res_heavy["risks"])


class TestGeminiAdvisorMocked:
    def test_gemini_text_only_success(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("GEMINI_API_KEY", "test-key-123")
        monkeypatch.setenv("GEMINI_MODEL", "gemini-2.5-flash")
        captured: dict = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured["url"] = str(request.url)
            captured["api_key"] = request.headers.get("x-goog-api-key")
            captured["body"] = json.loads(request.content.decode("utf-8"))
            return _gemini_json_response(
                {
                    "risk_level": "medium",
                    "headline": "კარგი ფასია, მაგრამ ფრონტალური დაზიანება შეამოწმე.",
                    "pros": ["კარგი დანაზოგი ბაზართან", "6 წლამდე ჰიბრიდის შეღავათი"],
                    "risks": ["Salvage ისტორია", "შესაძლო ფარული დაზიანება"],
                    "checklist": ["VIN შემოწმება", "აირბაგები", "Run & Drive"],
                    "photo_notes": None,
                }
            )

        calc, market = _sample_calc_and_market()
        with httpx.Client(transport=httpx.MockTransport(handler)) as http_client:
            result = analyze_deal(
                {"is_clean_title": False, "is_operable": True},
                calc,
                market,
                listing_notes="Front End",
                client=http_client,
            )

        assert captured["api_key"] == "test-key-123"
        assert "gemini-3.5-flash-lite:generateContent" in captured["url"]
        assert captured["body"]["generationConfig"]["responseMimeType"] == "application/json"
        assert result["source"] == "gemini"
        assert result["risk_level"] == "medium"
        assert result["photo_notes"] is None
        assert result["repair_breakdown"] is not None
        assert 3 <= len(result["repair_breakdown"]["items"]) <= 6

    def test_repair_breakdown_from_gemini_and_rule_based_zones(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("GEMINI_API_KEY", "")
        calc, market = _sample_calc_and_market()
        rb_res = analyze_deal(
            {"is_clean_title": False, "is_operable": False, "damage_type": "rear_end", "airbags_deployed": True},
            calc,
            market,
            listing_notes="Rear End damage",
        )
        bd = rb_res["repair_breakdown"]
        assert bd is not None
        assert 3 <= len(bd["items"]) <= 6
        assert bd["estimated_total_max_usd"] >= bd["estimated_total_min_usd"] > 0
        assert 1 <= len(bd["hidden_risks"]) <= 3
        assert any("უკანა" in item["part"] for item in bd["items"])
        assert any("აირბაგ" in item["part"] for item in bd["items"])

        # Gemini-provided repair_breakdown is preserved and normalized
        monkeypatch.setenv("GEMINI_API_KEY", "test-key-bd")

        def handler(request: httpx.Request) -> httpx.Response:
            return _gemini_json_response(
                {
                    "risk_level": "medium",
                    "headline": "წინა დაზიანება საჭიროებს შემოწმებას.",
                    "pros": ["კარგი ფასი"],
                    "risks": ["ფარული დაზიანება"],
                    "checklist": ["VIN შემოწმება"],
                    "photo_notes": "წინასწარი შეფასება.",
                    "repair_breakdown": {
                        "items": [
                            {"part": "წინა ბამპერი + შეღებვა", "min_usd": 300, "max_usd": 500, "note": "ხილული"},
                            {"part": "წინა მარჯვენა ფარი", "min_usd": 250, "max_usd": 450, "note": "ხილული"},
                            {"part": "რადიატორის ეკრანი", "min_usd": 200, "max_usd": 350, "note": "სავარაუდო"},
                        ],
                        "estimated_total_min_usd": 750,
                        "estimated_total_max_usd": 1300,
                        "hidden_risks": ["რადიატორის გაჟონვა", "რადარის სენსორი"],
                    },
                }
            )

        with httpx.Client(transport=httpx.MockTransport(handler)) as http_client:
            g_res = analyze_deal(
                {"is_clean_title": False, "is_operable": True},
                calc,
                market,
                listing_notes="Front End",
                images=[{"data_base64": _SAMPLE_B64, "mime_type": "image/jpeg"}],
                client=http_client,
            )
        g_bd = g_res["repair_breakdown"]
        assert g_bd["estimated_total_min_usd"] == 750
        assert g_bd["estimated_total_max_usd"] == 1300
        assert g_bd["items"][0]["part"] == "წინა ბამპერი + შეღებვა"
        assert len(g_bd["hidden_risks"]) == 2

    def test_no_fake_visible_damage_without_photo_or_notes(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("GEMINI_API_KEY", "")
        calc, market = _sample_calc_and_market()
        # No photo, no listing_notes, no explicit damage_type -> repair_breakdown MUST be None
        res_empty = analyze_deal(
            {"is_clean_title": True, "is_operable": True, "damage_type": None},
            calc,
            market,
            listing_notes="",
        )
        assert res_empty["repair_breakdown"] is None

        # Explicit damage_type WITHOUT photo/notes -> NEVER labeled "ხილული"
        res_zone_only = analyze_deal(
            {"is_clean_title": False, "is_operable": True, "damage_type": "front_end"},
            calc,
            market,
            listing_notes="",
        )
        bd = res_zone_only["repair_breakdown"]
        assert bd is not None
        assert all("ხილულ" not in item["note"] for item in bd["items"])

    def test_gemini_prompt_and_normalizer_forbid_fake_visible_damage(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from backend.ai.advisor import _build_gemini_prompt, _normalize_gemini_response

        prompt = _build_gemini_prompt(
            car_data={"make": "Toyota", "model": "Camry"},
            calculation_result={},
            market_comparison={},
            listing_notes="",
            image_count=0,
        )
        assert "არ გამოიგონო" in prompt
        assert "ხილული" in prompt

        # When neither photos nor notes exist, Gemini returning repair_breakdown without fallback is suppressed
        raw_fake = json.dumps(
            {
                "risk_level": "medium",
                "headline": "ზოგადი შეფასება",
                "pros": ["ა", "ბ"],
                "risks": ["გ", "დ"],
                "checklist": ["1", "2", "3"],
                "photo_notes": None,
                "repair_breakdown": {
                    "items": [{"part": "წინა ბამპერი", "min_usd": 300, "max_usd": 500, "note": "ხილული"}],
                    "estimated_total_min_usd": 300,
                    "estimated_total_max_usd": 500,
                    "hidden_risks": [],
                },
            },
            ensure_ascii=False,
        )
        norm = _normalize_gemini_response(raw_fake, has_images=False, fallback_breakdown=None, has_notes=False)
        assert norm["repair_breakdown"] is None

    def test_gemini_multimodal_with_images(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("GEMINI_API_KEY", "test-key-123")
        captured_parts: list = []

        def handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content.decode("utf-8"))
            captured_parts.extend(body["contents"][0]["parts"])
            return _gemini_json_response(
                {
                    "risk_level": "medium",
                    "headline": "წინა ბამპერის დაზიანება ჩანს.",
                    "pros": ["კარგი ფასი"],
                    "risks": ["ფარული რადიატორის რისკი"],
                    "checklist": ["VIN", "აირბაგი", "ფარები"],
                    "photo_notes": "წინა ბამპერი დაზიანებულია, კაპოტის ღრეჩო გადასამოწმებელია.",
                }
            )

        calc, market = _sample_calc_and_market()
        images = [
            {"data_base64": _SAMPLE_B64, "mime_type": "image/jpeg"},
            {"data_base64": f"data:image/png;base64,{_SAMPLE_B64}", "mime_type": "image/png"},
        ]
        with httpx.Client(transport=httpx.MockTransport(handler)) as http_client:
            result = analyze_deal({}, calc, market, images=images, client=http_client)

        inline_parts = [p for p in captured_parts if "inline_data" in p]
        assert len(inline_parts) == 2
        assert result["source"] == "gemini"
        assert result["photo_notes"] is not None
        assert "წინასწარ" in result["photo_notes"]

    def test_gemini_error_falls_back_to_rule_based(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        monkeypatch.setenv("GEMINI_API_KEY", "secret-test-key-never-log")

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(500, text="server error")

        calc, market = _sample_calc_and_market()
        with caplog.at_level("WARNING", logger="backend.ai.advisor"):
            with httpx.Client(transport=httpx.MockTransport(handler)) as http_client:
                result = analyze_deal({}, calc, market, client=http_client)

        assert result["source"] == "rule_based"
        assert result["risk_level"] in {"low", "medium", "high"}
        assert len(result["checklist"]) == 3
        assert "500" in caplog.text
        assert "secret-test-key-never-log" not in caplog.text

    def test_aq_key_falls_back_to_aiplatform_on_401(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("GEMINI_API_KEY", "AQ.secret-vertex-key")
        called_urls: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            called_urls.append(str(request.url))
            if "generativelanguage.googleapis.com" in str(request.url):
                return httpx.Response(401, json={"error": {"message": "Unauthorized"}})
            return _gemini_json_response({"ok": True})

        with httpx.Client(transport=httpx.MockTransport(handler)) as http_client:
            payload, endpoint = post_gemini_generate_content(
                {"contents": [{"parts": [{"text": "hi"}]}]},
                api_key="AQ.secret-vertex-key",
                model="gemini-2.5-flash",
                client=http_client,
            )

        assert endpoint == "aiplatform"
        assert len(called_urls) == 2
        assert "generativelanguage.googleapis.com" in called_urls[0]
        assert AIPLATFORM_GEMINI_API_URL.format(model="gemini-2.5-flash") == called_urls[1]
        assert "candidates" in payload

    def test_check_gemini_status_no_key_and_live_error_sanitized(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("GEMINI_API_KEY", "")
        st_empty = check_gemini_status()
        assert st_empty["key_loaded"] is False
        assert st_empty["live_ok"] is False
        assert st_empty["model"] == "gemini-3.5-flash-lite"

        monkeypatch.setenv("GEMINI_API_KEY", "AIzaSecretLeakCheck")

        def err_handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                403,
                json={"error": {"message": "API key AIzaSecretLeakCheck denied"}},
            )

        with httpx.Client(transport=httpx.MockTransport(err_handler)) as http_client:
            st_err = check_gemini_status(client=http_client)

        assert st_err["key_loaded"] is True
        assert st_err["live_ok"] is False
        assert st_err["status_code"] == 403
        assert "AIzaSecretLeakCheck" not in (st_err["error_message"] or "")

    def test_api_ai_status_endpoint(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(
            main_module,
            "check_gemini_status",
            lambda: {
                "key_loaded": True,
                "model": "gemini-2.5-flash",
                "live_ok": True,
                "endpoint": "generativelanguage",
                "status_code": 200,
                "error_message": None,
            },
        )
        response = client.get("/api/ai/status")
        assert response.status_code == 200
        assert response.json()["live_ok"] is True


class TestAiReviewEndpoint:
    def test_api_ai_review_rule_based(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("GEMINI_API_KEY", "")
        response = client.post(
            "/api/ai-review",
            json={
                "make": "Toyota",
                "model": "Camry",
                "auction": "copart",
                "hammer_price_usd": 8500,
                "origin_state": "GA",
                "model_year": 2022,
                "engine_cc": 2500,
                "fuel_type": "hybrid",
                "repair_mid_usd": 1500,
                "usd_to_gel_rate": 2.70,
                "listing_notes": "Front End damage",
            },
        )
        assert response.status_code == 200
        data = response.json()
        assert data["source"] == "rule_based"
        assert data["risk_level"] in {"low", "medium", "high"}
        assert len(data["pros"]) >= 2
        assert len(data["risks"]) >= 2
        assert len(data["checklist"]) == 3

    def test_api_ai_review_mocked_gemini_with_photo(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(
            main_module,
            "analyze_deal",
            lambda **kwargs: {
                "source": "gemini",
                "risk_level": "low",
                "headline": "მომგებიანი და სუფთა ვარიანტია.",
                "pros": ["დაბალი ფასი", "ჰიბრიდი"],
                "risks": ["Salvage"],
                "checklist": ["VIN", "აირბაგები", "Run & Drive"],
                "photo_notes": "მსუბუქი კოსმეტიკური დაზიანება (წინასწარი).",
            },
        )
        response = client.post(
            "/api/ai-review",
            json={
                "auction": "copart",
                "hammer_price_usd": 8500,
                "origin_state": "GA",
                "model_year": 2022,
                "engine_cc": 2500,
                "fuel_type": "hybrid",
                "usd_to_gel_rate": 2.70,
                "images": [{"data_base64": _SAMPLE_B64, "mime_type": "image/jpeg"}],
            },
        )
        assert response.status_code == 200
        assert response.json()["source"] == "gemini"
        assert response.json()["photo_notes"] is not None

    def test_api_ai_review_rejects_more_than_3_images(self) -> None:
        response = client.post(
            "/api/ai-review",
            json={
                "auction": "copart",
                "hammer_price_usd": 8500,
                "origin_state": "GA",
                "model_year": 2022,
                "engine_cc": 2000,
                "fuel_type": "petrol",
                "usd_to_gel_rate": 2.70,
                "images": [{"data_base64": _SAMPLE_B64, "mime_type": "image/jpeg"}] * 4,
            },
        )
        assert response.status_code == 422

    def test_api_ai_review_rejects_bad_mime_type(self) -> None:
        response = client.post(
            "/api/ai-review",
            json={
                "auction": "copart",
                "hammer_price_usd": 8500,
                "origin_state": "GA",
                "model_year": 2022,
                "engine_cc": 2000,
                "fuel_type": "petrol",
                "usd_to_gel_rate": 2.70,
                "images": [{"data_base64": _SAMPLE_B64, "mime_type": "image/gif"}],
            },
        )
        assert response.status_code == 400
