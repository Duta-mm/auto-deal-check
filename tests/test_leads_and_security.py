"""Tests for broker lead capture (SQLite + Telegram), admin auth, proxy IP trust, daily AI quota, and SEO/UI."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

import backend.main as main_module
from backend.leads.storage import (
    list_leads,
    normalize_georgian_phone,
    send_telegram_notification,
)

client = TestClient(main_module.app)


class TestLeadsAndAdminApi:
    def setup_method(self) -> None:
        main_module.ai_rate_limiter.reset()
        main_module.daily_ai_quota.reset()

    def test_phone_normalization(self) -> None:
        assert normalize_georgian_phone("599123456") == "+995599123456"
        assert normalize_georgian_phone("+995 599-12-34-56") == "+995599123456"
        with pytest.raises(ValueError):
            normalize_georgian_phone("12345")
        with pytest.raises(ValueError):
            normalize_georgian_phone("+1234567890")

    def test_create_lead_saves_to_sqlite_and_admin_can_list(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        db_path = tmp_path / "leads.db"
        monkeypatch.setattr(main_module, "LEADS_DB_PATH", db_path)
        monkeypatch.setenv("ADMIN_API_KEY", "super-secret-admin-key")
        monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "")
        monkeypatch.setenv("TELEGRAM_CHAT_ID", "")

        tg_calls = []
        monkeypatch.setattr(
            main_module,
            "send_telegram_notification",
            lambda lead: tg_calls.append(lead) or False,
        )

        res = client.post(
            "/api/leads",
            json={
                "name": "გიორგი",
                "phone": "599 12 34 56",
                "comment": "მინდა ზუსტი ფასი",
                "make": "Toyota",
                "model": "Camry",
                "year": 2022,
                "engine_cc": 2500,
                "fuel_type": "hybrid",
                "auction": "copart",
                "bid_usd": 7500,
                "estimated_total_usd": 13500,
                "us_state": "GA",
                "consent_accepted": True,
            },
        )
        assert res.status_code == 201
        body = res.json()
        assert body["ok"] is True
        assert body["id"] >= 1
        assert len(tg_calls) == 1
        assert tg_calls[0]["phone"] == "+995599123456"

        # Unauthenticated admin request -> 401
        assert client.get("/api/admin/leads").status_code == 401
        assert (
            client.get("/api/admin/leads", headers={"X-Admin-Key": "wrong"}).status_code
            == 401
        )

        # Authenticated admin request -> 200
        admin_res = client.get(
            "/api/admin/leads", headers={"X-Admin-Key": "super-secret-admin-key"}
        )
        assert admin_res.status_code == 200
        data = admin_res.json()
        assert data["count"] == 1
        assert data["leads"][0]["name"] == "გიორგი"
        assert data["leads"][0]["phone"] == "+995599123456"
        assert data["leads"][0]["consent_accepted"] is True

        # Direct storage verification
        assert len(list_leads(db_path=db_path)) == 1

    def test_admin_leads_returns_403_when_key_not_configured(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("ADMIN_API_KEY", "")
        res = client.get("/api/admin/leads", headers={"X-Admin-Key": "anything"})
        assert res.status_code == 403

    @pytest.mark.parametrize(
        "bad_payload",
        [
            {"name": "გიორგი", "phone": "599123456", "consent_accepted": False},
            {"name": "გიორგი", "phone": "12345", "consent_accepted": True},
            {"name": "გ", "phone": "599123456", "consent_accepted": True},
        ],
    )
    def test_create_lead_validation_returns_422(self, bad_payload: dict) -> None:
        res = client.post("/api/leads", json=bad_payload)
        assert res.status_code == 422

    def test_telegram_notification_success_and_failure_safe(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "secret-bot-token-xyz")
        monkeypatch.setenv("TELEGRAM_CHAT_ID", "123456")

        def ok_handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"ok": True})

        with httpx.Client(transport=httpx.MockTransport(ok_handler)) as c:
            assert send_telegram_notification({"id": 1, "name": "Test", "phone": "+995599123456"}, client=c) is True

        def fail_handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(500, text="boom")

        with caplog.at_level("WARNING", logger="backend.leads.storage"):
            with httpx.Client(transport=httpx.MockTransport(fail_handler)) as c:
                assert send_telegram_notification({"id": 2, "name": "Test", "phone": "+995599123456"}, client=c) is False

        assert "secret-bot-token-xyz" not in caplog.text


class TestProxyIpTrustAndDailyAiQuota:
    def setup_method(self) -> None:
        main_module.ai_rate_limiter.reset()
        main_module.daily_ai_quota.reset()
        self._orig_rate = main_module.ai_rate_limiter.max_requests

    def teardown_method(self) -> None:
        main_module.ai_rate_limiter.max_requests = self._orig_rate
        main_module.ai_rate_limiter.reset()
        main_module.daily_ai_quota.reset()

    def test_ignores_x_forwarded_for_when_trust_proxy_false(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("TRUST_PROXY_HEADERS", "false")
        monkeypatch.setenv("DAILY_AI_LIMIT", "100")
        monkeypatch.setenv("GEMINI_API_KEY", "")
        main_module.ai_rate_limiter.max_requests = 2

        payload = {"query": "ჰიბრიდი $14,000", "usd_to_gel_rate": 2.70}
        assert client.post("/api/recommend", json=payload, headers={"X-Forwarded-For": "1.1.1.1"}).status_code == 200
        assert client.post("/api/recommend", json=payload, headers={"X-Forwarded-For": "2.2.2.2"}).status_code == 200
        # Spoofed IP must NOT bypass rate limit when TRUST_PROXY_HEADERS=false
        blocked = client.post("/api/recommend", json=payload, headers={"X-Forwarded-For": "3.3.3.3"})
        assert blocked.status_code == 429

    def test_trusts_x_forwarded_for_when_enabled(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("TRUST_PROXY_HEADERS", "true")
        monkeypatch.setenv("DAILY_AI_LIMIT", "100")
        monkeypatch.setenv("GEMINI_API_KEY", "")
        main_module.ai_rate_limiter.max_requests = 1

        payload = {"query": "ჰიბრიდი $14,000", "usd_to_gel_rate": 2.70}
        assert client.post("/api/recommend", json=payload, headers={"X-Forwarded-For": "10.1.1.1"}).status_code == 200
        assert client.post("/api/recommend", json=payload, headers={"X-Forwarded-For": "10.1.1.2"}).status_code == 200
        assert client.post("/api/recommend", json=payload, headers={"X-Forwarded-For": "10.1.1.1"}).status_code == 429

    def test_daily_ai_quota_tracker_blocks_and_resets_next_utc_day(self) -> None:
        tracker = main_module.DailyAiQuotaTracker(daily_limit=2)
        day1 = datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc)
        day2 = day1 + timedelta(days=1)

        assert tracker.consume(now_utc=day1) is True
        assert tracker.consume(now_utc=day1) is True
        assert tracker.consume(now_utc=day1) is False
        assert tracker.status(now_utc=day1)["used"] == 2
        # Next UTC day automatically resets
        assert tracker.consume(now_utc=day2) is True
        assert tracker.status(now_utc=day2)["used"] == 1

    def test_endpoint_enforces_daily_ai_limit(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("DAILY_AI_LIMIT", "1")
        monkeypatch.setenv("GEMINI_API_KEY", "")
        main_module.ai_rate_limiter.max_requests = 100

        payload = {"query": "ჰიბრიდი $14,000", "usd_to_gel_rate": 2.70}
        assert client.post("/api/recommend", json=payload).status_code == 200
        blocked = client.post("/api/recommend", json=payload)
        assert blocked.status_code == 429
        assert "დღიური" in blocked.json()["detail"]


def test_frontend_seo_disclaimer_lead_cta_and_contrast() -> None:
    response = client.get("/")
    assert response.status_code == 200
    html = response.text
    for marker in (
        'name="description"',
        'property="og:title"',
        'property="og:description"',
        'property="og:type"',
        "--muted: #475569",
        "leadToggleBtn",
        "leadForm",
        "leadConsent",
        "privacyModal",
        "RS.ge-სა და გადამზიდავთან",
    ):
        assert marker in html
