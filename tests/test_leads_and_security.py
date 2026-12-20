"""Tests for broker lead capture (SQLite + Telegram), admin auth, proxy IP trust, daily AI quota, and SEO/UI."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

import backend.main as main_module
from backend.leads.storage import (
    init_leads_db,
    list_leads,
    normalize_contact_channel,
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

    def test_contact_channel_normalization_and_sqlite_migration(self, tmp_path: Path) -> None:
        assert normalize_contact_channel(None) == "whatsapp"
        assert normalize_contact_channel("  Telegram ") == "telegram"
        assert normalize_contact_channel("phone") == "phone"
        with pytest.raises(ValueError):
            normalize_contact_channel("viber")

        # Create a legacy leads table without contact_channel column
        legacy_db = tmp_path / "legacy_leads.db"
        with sqlite3.connect(legacy_db) as conn:
            conn.execute(
                """
                CREATE TABLE leads (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_at TEXT NOT NULL,
                    name TEXT NOT NULL,
                    phone TEXT NOT NULL,
                    comment TEXT,
                    make TEXT,
                    model TEXT,
                    year INTEGER,
                    engine_cc INTEGER,
                    fuel_type TEXT,
                    auction TEXT,
                    bid_usd REAL,
                    target_budget_usd REAL,
                    estimated_total_usd REAL,
                    us_state TEXT,
                    consent_accepted INTEGER NOT NULL,
                    client_ip TEXT
                )
                """
            )
            conn.execute(
                "INSERT INTO leads (created_at, name, phone, consent_accepted) VALUES (?, ?, ?, ?)",
                ("2026-12-01T00:00:00+00:00", "ლევანი", "+995599000111", 1),
            )
            conn.commit()

        init_leads_db(legacy_db)
        rows = list_leads(db_path=legacy_db)
        assert len(rows) == 1
        assert rows[0]["name"] == "ლევანი"
        assert rows[0]["contact_channel"] == "whatsapp"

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
                "contact_channel": "telegram",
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
        assert body["contact_channel"] == "telegram"
        assert "Telegram" in body["message"]
        assert len(tg_calls) == 1
        assert tg_calls[0]["phone"] == "+995599123456"
        assert tg_calls[0]["contact_channel"] == "telegram"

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
        assert data["leads"][0]["contact_channel"] == "telegram"
        assert data["leads"][0]["consent_accepted"] is True

        # Direct storage verification
        assert len(list_leads(db_path=db_path)) == 1

    def test_honeypot_blocks_spam_silently_without_saving_or_notifying(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        db_path = tmp_path / "leads.db"
        monkeypatch.setattr(main_module, "LEADS_DB_PATH", db_path)

        tg_calls = []
        monkeypatch.setattr(
            main_module,
            "send_telegram_notification",
            lambda lead: tg_calls.append(lead) or True,
        )

        res = client.post(
            "/api/leads",
            json={
                "name": "Spam Bot",
                "phone": "+995599111222",
                "contact_channel": "whatsapp",
                "website": "https://spam.example",
                "consent_accepted": True,
            },
        )
        assert res.status_code == 200
        assert res.json() == {"ok": True, "lead_id": None}
        assert len(tg_calls) == 0
        assert list_leads(db_path=db_path) == []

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
        captured_text: list[str] = []

        def ok_handler(request: httpx.Request) -> httpx.Response:
            payload = json.loads(request.content.decode("utf-8"))
            captured_text.append(payload.get("text", ""))
            return httpx.Response(200, json={"ok": True})

        with httpx.Client(transport=httpx.MockTransport(ok_handler)) as c:
            assert (
                send_telegram_notification(
                    {
                        "id": 1,
                        "name": "Test",
                        "phone": "+995599123456",
                        "contact_channel": "phone",
                    },
                    client=c,
                )
                is True
            )

        assert "საკონტაქტო არხი: ზარი" in captured_text[0]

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
        "leadWebsite",
        'name="leadChannel"',
        'value="whatsapp"',
        'value="phone"',
        'value="telegram"',
        'aria-hidden="true"',
        'tabindex="-1"',
        'autocomplete="off"',
        "თბილისი, საქართველო",
        "2026 წლის დეკემბერი",
        "footerContactBtn",
        "privacyModal",
        "RS.ge-სა და გადამზიდავთან",
    ):
        assert marker in html

    # Lead CTA card must be placed directly below Hero Verdict card (above Block 2)
    hero_pos = html.index('id="heroCard"')
    lead_pos = html.index('id="leadCtaCard"')
    groups_pos = html.index("ხარჯების სტრუქტურა")
    assert hero_pos < lead_pos < groups_pos

    # Final UX/UI & Conversion elements
    for ux_marker in (
        "ვიცი მანქანა, მინდა ფასი",
        "დათვალე ჩამოყვანა, განბაჟება და რემონტი",
        "ვიცი ბიუჯეტი, მირჩიე მანქანა",
        "AI შეგირჩევს მანქანებს შენს ფასში",
        "სულ საქართველოში:",
        'id="mobileStickyBar"',
        'id="mobileStickyCta"',
        'id="calcWakeupBanner"',
        'id="recWakeupBanner"',
        "სერვერი იღვიძებს, გთხოვთ დაელოდოთ (15–25 წამი)...",
        "დაზიანებული (Salvage)",
        "სუფთა ისტორია (Clean)",
        "წინასწარი ფსონი (Pre-bid)",
        "ცოცხალი აუქციონი (Live)",
        "აუქციონის ტარიფი",
        "font-variant-numeric: tabular-nums",
        "focus-visible",
        "min-height: 44px",
        "font-size: 16px",
        'id="advancedAccordion"',
        "legCarPct",
    ):
        assert ux_marker in html, f"Missing UX marker: {ux_marker}"

    # Verify no UI emoji remains in rendered HTML/JS
    import re
    emoji_pat = re.compile(
        r"[\U0001F000-\U0001FAFF\U00002600-\U000027BF\U00002B00-\U00002BFF\U00002300-\U000023FF\uFE0F]"
    )
    assert not emoji_pat.search(html), "Unexpected emoji found in frontend/index.html"
