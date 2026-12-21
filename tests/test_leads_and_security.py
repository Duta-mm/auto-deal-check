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
    ANALYTICS_EVENTS_ALLOWLIST,
    extract_referrer_domain,
    get_analytics_stats,
    init_leads_db,
    list_leads,
    normalize_contact_channel,
    normalize_georgian_phone,
    save_analytics_event,
    send_telegram_notification,
)

client = TestClient(main_module.app)


class TestLeadsAndAdminApi:
    def setup_method(self) -> None:
        main_module.ai_rate_limiter.reset()
        main_module.leads_rate_limiter.reset()
        main_module.recalls_rate_limiter.reset()
        main_module.daily_ai_quota.reset()
        main_module.recommend_daily_quota.reset()

    def test_phone_normalization(self) -> None:
        assert normalize_georgian_phone("599123456") == "+995599123456"
        assert normalize_georgian_phone("+995 599-12-34-56") == "+995599123456"
        assert normalize_georgian_phone("+1 555 123 4567") == "+15551234567"
        assert normalize_georgian_phone("+4915123456789") == "+4915123456789"
        with pytest.raises(ValueError):
            normalize_georgian_phone("12345")
        with pytest.raises(ValueError):
            normalize_georgian_phone("1234567890")
        with pytest.raises(ValueError):
            normalize_georgian_phone("+123456")

    def test_create_lead_accepts_international_e164_phone(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        db_path = tmp_path / "intl_leads.db"
        monkeypatch.setattr(main_module, "LEADS_DB_PATH", db_path)
        monkeypatch.setattr(main_module, "send_telegram_notification", lambda lead: False)

        res = client.post(
            "/api/leads",
            json={
                "name": "ნინო",
                "phone": "+1 (555) 234-5678",
                "contact_channel": "whatsapp",
                "consent_accepted": True,
            },
        )
        assert res.status_code == 201
        rows = list_leads(db_path=db_path)
        assert len(rows) == 1
        assert rows[0]["phone"] == "+15552345678"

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

    def test_leads_rate_limit_blocks_sixth_request_per_minute(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        db_path = tmp_path / "leads_rl.db"
        monkeypatch.setattr(main_module, "LEADS_DB_PATH", db_path)
        monkeypatch.setattr(main_module, "send_telegram_notification", lambda lead: False)
        main_module.leads_rate_limiter.reset()

        payload = {
            "name": "გიორგი",
            "phone": "599123456",
            "contact_channel": "whatsapp",
            "consent_accepted": True,
        }
        for _ in range(5):
            assert client.post("/api/leads", json=payload).status_code == 201
        blocked = client.post("/api/leads", json=payload)
        assert blocked.status_code == 429
        assert "5" in blocked.json()["detail"]

    def test_recalls_rate_limit_blocks_thirty_first_request_per_minute(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            main_module,
            "get_vehicle_recalls",
            lambda make, model, year: {"count": 0, "recalls": [], "source": "mock"},
        )
        main_module.recalls_rate_limiter.reset()

        for _ in range(30):
            res = client.get("/api/recalls?make=Toyota&model=Camry&year=2022")
            assert res.status_code == 200
        blocked = client.get("/api/recalls?make=Toyota&model=Camry&year=2022")
        assert blocked.status_code == 429
        assert "30" in blocked.json()["detail"]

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
        main_module.leads_rate_limiter.reset()
        main_module.recalls_rate_limiter.reset()
        main_module.daily_ai_quota.reset()
        main_module.recommend_daily_quota.reset()
        self._orig_rate = main_module.ai_rate_limiter.max_requests

    def teardown_method(self) -> None:
        main_module.ai_rate_limiter.max_requests = self._orig_rate
        main_module.ai_rate_limiter.reset()
        main_module.daily_ai_quota.reset()
        main_module.recommend_daily_quota.reset()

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

    def test_recommend_not_blocked_when_ai_review_daily_quota_exhausted(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("DAILY_AI_LIMIT", "1")
        monkeypatch.setenv("GEMINI_API_KEY", "")
        main_module.ai_rate_limiter.max_requests = 100
        main_module.daily_ai_quota.reset()
        main_module.recommend_daily_quota.reset()

        ai_payload = {
            "make": "Toyota",
            "model": "Camry",
            "auction": "copart",
            "hammer_price_usd": 8500,
            "origin_state": "GA",
            "model_year": 2022,
            "engine_cc": 2500,
            "fuel_type": "hybrid",
            "usd_to_gel_rate": 2.60,
        }
        assert client.post("/api/ai-review", json=ai_payload).status_code == 200
        assert client.post("/api/ai-review", json=ai_payload).status_code == 429

        # Budget recommender keeps working with its independent quota
        rec_res = client.post(
            "/api/recommend",
            json={"query": "ჰიბრიდი $14,000", "usd_to_gel_rate": 2.60},
        )
        assert rec_res.status_code == 200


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
        "2026 დეკემბერი",
        "footerContactBtn",
        "privacyModal",
        "RS.ge-სა და გადამზიდავთან",
    ):
        assert marker in html

    # 2-column desktop layout: compact controls -> 3-tab result card -> single CTA button -> #leadModal bottom sheet
    hero_pos = html.index('id="heroCard"')
    lead_pos = html.index('id="leadCtaCard"')
    modal_pos = html.index('id="leadModal"')
    assert hero_pos < lead_pos < modal_pos
    assert html.index('id="rtabCosts"') < html.index('id="rtabAi"') < html.index('id="rtabRisks"')

    # Verify large green blocks (#047857 / #ecfdf5) and old brand name are completely removed
    assert "#047857" not in html.lower()
    assert "#ecfdf5" not in html.lower()
    assert "AUTO DEAL CHECK" not in html

    # Double-border elimination on search and price inputs
    assert "border: none !important; box-shadow: none !important; outline: none !important; background: transparent !important;" in html

    # 3-tab Revolut/Stripe/Apple FinTech elements + wide desktop 2-column layout
    for ux_marker in (
        "გაიგე სავარაუდო სრული ღირებულება თბილისამდე",
        "სავარაუდო სრული ღირებულება თბილისამდე (2026)",
        'property="og:image" content="/og-image.png"',
        'id="heroSubMeta"',
        'id="customsFormulaLine"',
        'href="https://www.rs.ge"',
        "რა არ შედის ამ ჯამში:",
        "5–8 კვირა",
        'id="staticChecklist"',
        "ყიდვამდე გადაამოწმე",
        "TERM_TIPS",
        "Buyer Fee",
        "Run &amp; Drive",
        "შეფასებითია",
        "ჩასვი Copart / IAAI ლინკი ან აირჩიე მოდელი",
        'class="search-pill"',
        "ფასით დათვლა",
        "ბიუჯეტით",
        "მიიღე შეთავაზება ბროკერისგან",
        "AI რემონტი",
        "ბიუჯეტით შერჩევა",
        "overflow-x: hidden",
        "max-width: 1120px",
        "grid-template-columns: minmax(0, 390px) minmax(0, 1fr)",
        "align-self: start",
        'id="heroPhotoThumb"',
        "scrollToResultOnMobile(",
        'id="rtabAiBadge"',
        'id="rtabRiskBadge"',
        'id="goAiTabBtn"',
        'id="leadSummaryChip"',
        "updateLeadSubmitState(",
        "hasDamageEvidence(",
        "calcSeq",
        "aiSeq",
        "smartSeq",
        "history-below",
        'mode: "max_bid"',
        "grid-template-columns: repeat(3, minmax(0, 1fr))",
        "ზოგადი ფინანსური შეფასება",
        "ნახე AI დაზიანების და რემონტის ანალიზი",
        "top: 16px",
        "appearance: none",
        "syncModelSelection(",
        "text-decoration: none",
        'id="tabPanelCosts"',
        'id="tabPanelAi"',
        'id="tabPanelRisks"',
        'id="detailsAccordion"',
        'id="leadModal"',
        'class="modal-backdrop sheet-mobile hidden"',
        "backdrop-filter: blur(16px)",
        "padding-bottom: calc(140px + env(safe-area-inset-bottom))",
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
        'id="recModal"',
    ):
        assert ux_marker in html, f"Missing UX marker: {ux_marker}"

    # Verify single clean 4-point checklist (no duplicate)
    assert html.count('id="staticChecklist"') == 1
    assert html.count('class="static-checklist-item"') == 4

    # Verify no UI emoji and no uppercase transform remains in rendered HTML/JS
    import re
    emoji_pat = re.compile(
        r"[\U0001F000-\U0001FAFF\U00002600-\U000027BF\U00002B00-\U00002BFF\U00002300-\U000023FF\uFE0F]"
    )
    assert not emoji_pat.search(html), "Unexpected emoji found in frontend/index.html"
    assert not re.search(r"text-transform\s*:\s*uppercase", html, re.I)

    # Compare modal, WhatsApp share, PDF print report, recalls, and funnel tracking markers
    for feat_marker in (
        "trackEvent(",
        "/api/events",
        'id="compareAddBtn"',
        'id="headerCompareBtn"',
        'id="compareModal"',
        'id="modelPickerBtn"',
        'id="modelPickerModal"',
        'id="sliderBubble"',
        'id="tryExampleLotBtn"',
        'id="idleBudgetRecBtn"',
        "roundPercentagesExact100(",
        "ბიუჯეტში ჯდება",
        "დაბალი ბიდის გამო აუქციონზე მოსალოდნელია უფრო მძიმე დაზიანება",
        'window.addEventListener("scroll", hideTip, { passive: true })',
        "resetToIdle(",
        "შედარებაში დამატება",
        "საუკეთესო ფასი",
        "საუკეთესო დანაზოგი",
        'id="whatsappShareBtn"',
        "https://wa.me/?text=",
        'id="pdfExportBtn"',
        "window.print()",
        "@media print",
        'id="printReportHeader"',
        "NBG კურსი იტვირთება...",
        "კურსი ხელით (USD → GEL)",
        "cost-src-tag",
        "შენი ფსონი",
        "ტარიფით",
        "შეფასებითი",
        "კანონით",
        "სავარაუდო",
        "მაქსიმუმ 90 დღე",
        "1–2 პარტნიორ ბროკერს",
        "მონაცემების წაშლა",
        "Copart / IAAI ლინკი ან VIN",
        'aria-label="დაზიანების აღწერა"',
        "grid-template-columns: repeat(4, minmax(0, 1fr))",
        "getTbilisiDateStr",
        'id="aiRepairBreakdown"',
        "ai-disclaimer",
        "AI შეფასება საორიენტაციოა — საბოლოო გადაწყვეტილებამდე გადაამოწმეთ სპეციალისტთან",
        "<strong>BidCheck</strong> ·",
        'min="5000" max="35000" step="500"',
        'id="reliabilityCard"',
        "გადათვალე 2020-ზე",
        "მაქს. გონივრული ბიდი",
        "closest_alternatives",
        "recClosestBox",
        'id="smartPhotoGallery"',
        'id="recallsBox"',
        "/api/recalls",
        'addEventListener("paste"',
        "სავარაუდოდ ~",
        "მსუბუქი სცენარი:",
        "buildMyAutoUrl(",
        "hero-band",
        "linear-gradient(135deg, #0f2557",
        'id="priceRangeSlider"',
        'min="2000" max="25000" step="100"',
        'class="year-chip"',
        "result-head",
        "share-grid",
        "fill='%232563eb'",
    ):
        assert feat_marker in html, f"Missing feature marker: {feat_marker}"
    assert "2.70" not in html
    assert "სულ: $" not in html
    assert "overrideCamryHybrid: true" not in html
    assert "site:myauto.ge" not in html
    assert "მოძებნე რეალური მანქანები საქართველოში" not in html
    assert html.index('id="heroNumbersWrap"') < html.index('id="verdictText"') < html.index('id="shareGrid"')


def test_gemini_prompt_forbids_cyrillic_and_russian_words() -> None:
    from backend.ai.advisor import _build_gemini_prompt

    prompt = _build_gemini_prompt(
        car_data={"make": "Toyota", "model": "Camry", "year": 2022},
        calculation_result={},
        market_comparison={},
        listing_notes="front end",
        image_count=0,
    )
    assert "BidCheck" in prompt
    assert "AUTO DEAL CHECK" not in prompt
    assert "წერე მხოლოდ სუფთა, ბუნებრივი ქართული ავტოტერმინოლოგიით" in prompt
    assert "არანაირი რუსული სიტყვები, კირილიცა" in prompt
    assert "მკაცრად აკრძალულია ინგლისური კოდის ტოკენების, snake_case" in prompt
    assert "is_operable: true" in prompt
    assert "front_end" in prompt


def test_m_copart_com_allowed_and_parsed() -> None:
    from backend.auctions.decoder import parse_auction_url, validate_allowed_auction_url

    url = "https://m.copart.com/lot/12345678/2021-toyota-camry-se-ga-atlanta"
    auction, safe_url = validate_allowed_auction_url(url)
    assert auction == "copart"
    assert safe_url == url
    parsed = parse_auction_url(url)
    assert parsed.auction == "copart"
    assert parsed.lot_id == "12345678"
    assert parsed.year == 2021
    assert parsed.make == "Toyota"


@pytest.mark.parametrize("bad_price", [0, -500, 100, 99_999_999])
def test_calculate_rejects_extreme_hammer_prices(bad_price: float) -> None:
    res = client.post(
        "/api/calculate",
        json={
            "make": "Toyota",
            "model": "Camry",
            "auction": "copart",
            "hammer_price_usd": bad_price,
            "origin_state": "GA",
            "model_year": 2022,
            "engine_cc": 2500,
            "fuel_type": "petrol",
        },
    )
    assert res.status_code == 422


@pytest.mark.parametrize("bad_budget", [0, -1000, 99_999_999])
def test_max_bid_rejects_extreme_budgets(bad_budget: float) -> None:
    res = client.post(
        "/api/max-bid",
        json={
            "target_total_budget_usd": bad_budget,
            "make": "Toyota",
            "model": "Camry",
            "auction": "copart",
            "origin_state": "GA",
            "model_year": 2022,
            "engine_cc": 2500,
            "fuel_type": "petrol",
        },
    )
    assert res.status_code == 422


def test_max_bid_fetches_fx_rate_only_once(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.market.fx import ExchangeRateResult

    fx_calls = 0

    def fake_fx() -> ExchangeRateResult:
        nonlocal fx_calls
        fx_calls += 1
        return ExchangeRateResult(rate=2.62, source="nbg", cached=True)

    monkeypatch.setattr(main_module, "get_usd_to_gel_rate", fake_fx)
    res = client.post(
        "/api/max-bid",
        json={
            "target_total_budget_usd": 14000,
            "make": "Toyota",
            "model": "Camry",
            "auction": "copart",
            "origin_state": "GA",
            "model_year": 2022,
            "engine_cc": 2500,
            "fuel_type": "hybrid",
        },
    )
    assert res.status_code == 200
    assert res.json()["fits_budget"] is True
    assert fx_calls == 1


def test_fx_negative_cache_caches_fallback_for_five_minutes() -> None:
    from backend.market.fx import (
        DEFAULT_FALLBACK_RATE,
        FALLBACK_CACHE_TTL_SECONDS,
        clear_fx_cache,
        get_usd_to_gel_rate,
    )

    clear_fx_cache()
    calls = 0

    def fail_handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        raise httpx.ConnectTimeout("timeout")

    try:
        with httpx.Client(transport=httpx.MockTransport(fail_handler)) as c:
            r1 = get_usd_to_gel_rate(client=c, now=2000.0)
            r2 = get_usd_to_gel_rate(client=c, now=2000.0 + FALLBACK_CACHE_TTL_SECONDS - 10)
            r3 = get_usd_to_gel_rate(client=c, now=2000.0 + FALLBACK_CACHE_TTL_SECONDS + 10)
        assert r1.source == "fallback"
        assert r1.rate == pytest.approx(DEFAULT_FALLBACK_RATE)
        assert r2.source == "fallback"
        assert r2.cached is True
        assert r3.cached is False
        assert calls == 2
    finally:
        clear_fx_cache()


def test_ai_advisor_caches_photoless_requests_for_one_hour(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.ai.advisor import AI_CACHE_TTL_SECONDS, analyze_deal, clear_ai_cache

    clear_ai_cache()
    monkeypatch.setenv("GEMINI_API_KEY", "test-key-cache")
    calls = 0

    def fake_gemini(**kwargs):
        nonlocal calls
        calls += 1
        return {
            "source": "gemini",
            "risk_level": "low",
            "headline": f"შედეგი #{calls}",
            "pros": ["ა", "ბ"],
            "risks": ["გ", "დ"],
            "checklist": ["1", "2", "3"],
            "photo_notes": None,
            "repair_breakdown": None,
        }

    monkeypatch.setattr("backend.ai.advisor._call_gemini_api", fake_gemini)
    car = {"make": "Toyota", "model": "Camry", "model_year": 2022, "damage_type": "front_end"}
    calc = {"hammer_price": {"usd": 9500}, "customs": {"vehicle_age_years": 4, "fuel_type": "petrol"}}
    mc = {"verdict": "great_deal"}
    try:
        r1 = analyze_deal(car, calc, mc, listing_notes="Front End", now=5000.0)
        r2 = analyze_deal(car, calc, mc, listing_notes="front end", now=5000.0 + AI_CACHE_TTL_SECONDS - 10)
        r3 = analyze_deal(car, calc, mc, listing_notes="Front End", now=5000.0 + AI_CACHE_TTL_SECONDS + 10)
        assert calls == 2
        assert r1["headline"] == "შედეგი #1"
        assert r2["headline"] == "შედეგი #1"
        assert r3["headline"] == "შედეგი #2"
    finally:
        clear_ai_cache()


def test_frontend_production_bugfix_markers() -> None:
    res = client.get("/")
    assert res.status_code == 200
    html = res.text
    for marker in (
        "savedBidUsd",
        "savedBudgetUsd",
        "ვერ ამოვიცანით",
        "normalizeSearchKa(",
        "splitMakeModelNoDup(",
        "გზა და საკომისიო",
        "single-card",
        'id="aiInitialBtn"',
        "clearAiResult()",
        "clearStaleResult()",
        "500-დან $150,000-მდე",
        "3,000-დან $200,000-მდე",
    ):
        assert marker in html, f"Missing marker: {marker}"
    # Initial init() and paste handler must NOT auto-call handleAi();
    # handleSmartFill() auto-runs handleAi() when real bid price is known.
    init_tail = html[html.index("async function init()"):]
    assert "handleAi();" not in init_tail[init_tail.index("applyQueryParams()"):]
    assert "applyPreset(camry" not in init_tail
    smart_fn = html[html.index("async function handleSmartFill()"):html.index("function renderStrip()")]
    assert "handleAi();" in smart_fn
    paste_block = html[html.index('addEventListener("paste"'):html.index('privacyOpenBtn')]
    assert "handleAi()" not in paste_block

    for extra_marker in (
        'id="awaitingPriceBox"',
        'id="autoBidNotice"',
        'id="detailsBody"',
        "setAwaitingPriceState(",
        "scheduleAutoAi(700)",
        "normalizeSourceLayer(",
        "დაიწყე გამოთვლა",
        "მაგალითის ნახვა (2022 Camry)",
        "ბიუჯეტით შერჩევა",
        "აირბაგები, ლანჟერონები და ძარა ფოტოებზე",
        "ტაითლის ტიპი (Clean Title / Salvage)",
        'id="idlePreviewCard"',
        'id="marketCompareBar"',
        "cost-legend-row",
        'inputmode="numeric"',
        "has-sticky-bar",
        "viewport-fit=cover",
        "ბიდი $0-ია · ნაჩვენებია მაქს. გონივრული ბიდი",
        "smartJustFocused",
        "ფასი მოცემულია ავტოდილერის/ბროკერის საკომისიოს გარეშე",
        'trackEvent("smart_fill"',
        'id="leadWhatsappBtn"',
        "უფასოა • პარტნიორი ბროკერი დაგიკავშირდება სამუშაო საათებში",
        'id="demoBadge"',
        "მაგალითი",
        'id="quickFuelRow"',
        "DUAL_FUEL_MODELS",
        'id="specEstHint"',
        "font-size: 16px",
        "line-height: 1.55",
    ):
        assert extra_marker in html, f"Missing marker: {extra_marker}"
    assert "AUTO DEAL CHECK" not in html
    assert "empty-initial" not in html


def test_copart_erv_never_used_as_auction_bid() -> None:
    from backend.auctions.decoder import fetch_copart_lot_details

    def no_bid_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "data": {
                    "lotDetails": {
                        "hb": 0,
                        "currentBid": 0,
                        "highBid": 0,
                        "la": 24500,
                        "lcy": 2022,
                        "mkn": "TOYOTA",
                        "lm": "COROLLA CROSS",
                        "ft": "GAS",
                        "egn": "2.0L 4",
                    }
                }
            },
        )

    with httpx.Client(transport=httpx.MockTransport(no_bid_handler)) as c:
        res = fetch_copart_lot_details("55551234", client=c)
    assert res is not None
    assert res["hammer_price_usd"] is None
    assert res["estimated_retail_usd"] == pytest.approx(24500.0)

    def bin_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "data": {
                    "lotDetails": {
                        "hb": 0,
                        "la": 24500,
                        "buyItNowPrice": 9800,
                        "lcy": 2022,
                        "mkn": "TOYOTA",
                        "lm": "CAMRY",
                    }
                }
            },
        )

    with httpx.Client(transport=httpx.MockTransport(bin_handler)) as c:
        res_bin = fetch_copart_lot_details("55559999", client=c)
    assert res_bin is not None
    assert res_bin["hammer_price_usd"] == pytest.approx(9800.0)
    assert res_bin["estimated_retail_usd"] == pytest.approx(24500.0)


def test_corolla_cross_matches_suv_not_sedan_corolla() -> None:
    from backend.market.comparison import find_catalog_entry

    cross = find_catalog_entry("Toyota", "Corolla Cross")
    assert cross is not None
    assert cross["id"] == "toyota-corolla-cross"
    assert cross["default_vehicle_size"] == "suv"

    sedan = find_catalog_entry("Toyota", "Corolla SE")
    assert sedan is not None
    assert sedan["id"] == "toyota-corolla"
    assert sedan["default_vehicle_size"] == "sedan"


def test_lead_lot_url_and_vin_saved_migrated_and_sent_to_telegram(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    legacy_db = tmp_path / "legacy_no_lot.db"
    with sqlite3.connect(legacy_db) as conn:
        conn.execute(
            """
            CREATE TABLE leads (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at TEXT NOT NULL,
                name TEXT NOT NULL,
                phone TEXT NOT NULL,
                comment TEXT,
                contact_channel TEXT NOT NULL DEFAULT 'whatsapp',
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
        conn.commit()

    monkeypatch.setattr(main_module, "LEADS_DB_PATH", legacy_db)
    main_module.leads_rate_limiter.reset()
    tg_calls: list[dict] = []
    monkeypatch.setattr(
        main_module,
        "send_telegram_notification",
        lambda lead: tg_calls.append(lead) or True,
    )

    res = client.post(
        "/api/leads",
        json={
            "name": "დავით",
            "phone": "599123456",
            "contact_channel": "whatsapp",
            "consent_accepted": True,
            "make": "Toyota",
            "model": "Camry",
            "year": 2022,
            "lot_url": "https://www.copart.com/lot/12345678/2022-toyota-camry",
            "vin": "4t1g11ak0nu123456",
        },
    )
    assert res.status_code == 201
    rows = list_leads(db_path=legacy_db)
    assert len(rows) == 1
    assert rows[0]["lot_url"] == "https://www.copart.com/lot/12345678/2022-toyota-camry"
    assert rows[0]["vin"] == "4T1G11AK0NU123456"
    assert tg_calls[0]["lot_url"] == rows[0]["lot_url"]
    assert tg_calls[0]["vin"] == rows[0]["vin"]

    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "bot-token")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "999")
    sent_texts: list[str] = []

    def ok_handler(request: httpx.Request) -> httpx.Response:
        sent_texts.append(json.loads(request.content.decode("utf-8"))["text"])
        return httpx.Response(200, json={"ok": True})

    with httpx.Client(transport=httpx.MockTransport(ok_handler)) as c:
        assert send_telegram_notification(rows[0], client=c) is True
    assert "VIN: 4T1G11AK0NU123456" in sent_texts[0]
    assert "ლოტის ბმული: https://www.copart.com/lot/12345678/2022-toyota-camry" in sent_texts[0]


def test_og_image_png_served() -> None:
    res = client.get("/og-image.png")
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("image/png")
    assert len(res.content) > 10_000


def test_options_exposes_whatsapp_number_when_configured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("WHATSAPP_NUMBER", "")
    assert client.get("/api/options").json()["whatsapp_number"] is None

    monkeypatch.setenv("WHATSAPP_NUMBER", "+995 599 11 22 33")
    assert client.get("/api/options").json()["whatsapp_number"] == "995599112233"


def test_smart_fill_analytics_aggregates_source_layers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "decode_layers.db"
    monkeypatch.setattr(main_module, "LEADS_DB_PATH", db_path)
    monkeypatch.setenv("ADMIN_API_KEY", "decode-stats-key")
    main_module.events_rate_limiter.reset()

    for layer in ("copart_live", "slug", "slug", "vin_nhtsa", "catalog", "failed"):
        r = client.post(
            "/api/events",
            json={
                "event_name": "smart_fill",
                "source": "direct",
                "session_id": "s-decode",
                "meta": {"source_layer": layer, "ok": layer != "failed"},
            },
        )
        assert r.status_code == 201

    stats = client.get("/api/admin/stats", headers={"X-Admin-Key": "decode-stats-key"})
    assert stats.status_code == 200
    body = stats.json()
    expected = {"copart_live": 1, "slug": 2, "vin_nhtsa": 1, "catalog": 1, "failed": 1}
    assert body["last_7_days"]["decode_source_layers"] == expected
    assert body["all_time"]["decode_source_layers"] == expected


def test_root_injects_cached_nbg_rate_when_available(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.market.fx import DEFAULT_FALLBACK_RATE, ExchangeRateResult

    assert DEFAULT_FALLBACK_RATE == pytest.approx(2.59)

    monkeypatch.setattr(main_module, "get_cached_usd_to_gel_rate", lambda: None)
    res_empty = client.get("/")
    assert res_empty.status_code == 200
    assert "NBG კურსი იტვირთება..." in res_empty.text
    assert "2.70" not in res_empty.text

    monkeypatch.setattr(
        main_module,
        "get_cached_usd_to_gel_rate",
        lambda: ExchangeRateResult(
            rate=2.615,
            source="nbg",
            cached=True,
            currency_date="2026-12-20T00:00:00.000Z",
        ),
    )
    tbilisi_today = datetime.now(timezone(timedelta(hours=4))).strftime("%d.%m.%Y")
    res_cached = client.get("/")
    assert res_cached.status_code == 200
    assert f"{tbilisi_today} · NBG: 1$ = 2.62 ₾" in res_cached.text
    assert "NBG კურსი იტვირთება..." not in res_cached.text


class TestAnalyticsAndGa4:
    def setup_method(self) -> None:
        main_module.events_rate_limiter.reset()

    def test_events_allowlist_and_referrer_domain_extraction(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        db_path = tmp_path / "analytics.db"
        monkeypatch.setattr(main_module, "LEADS_DB_PATH", db_path)

        assert extract_referrer_domain("https://www.facebook.com/groups/auto?foo=bar") == "facebook.com"
        assert extract_referrer_domain("") is None

        # Reject event outside allowlist
        bad = client.post("/api/events", json={"event_name": "evil_custom_event"})
        assert bad.status_code == 422

        # Accept every allowlisted event
        for evt in ANALYTICS_EVENTS_ALLOWLIST:
            res = client.post(
                "/api/events",
                json={
                    "event_name": evt,
                    "source": "Instagram_Ads",
                    "referrer": "https://www.instagram.com/reel/123",
                    "session_id": "sess-1",
                    "meta": {"make": "Toyota"},
                },
            )
            assert res.status_code == 201
            assert res.json()["ok"] is True

        # Empty source defaults to direct
        res_direct = client.post(
            "/api/events",
            json={"event_name": "page_view", "source": "", "session_id": "sess-2"},
        )
        assert res_direct.status_code == 201

        with sqlite3.connect(db_path) as conn:
            rows = conn.execute(
                "SELECT event_name, source, referrer FROM analytics_events ORDER BY id ASC"
            ).fetchall()
        assert rows[0] == ("page_view", "instagram_ads", "instagram.com")
        assert rows[-1] == ("page_view", "direct", None)

    def test_admin_stats_auth_and_7d_vs_all_time_aggregation(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        db_path = tmp_path / "stats.db"
        monkeypatch.setattr(main_module, "LEADS_DB_PATH", db_path)
        monkeypatch.setenv("ADMIN_API_KEY", "")

        assert client.get("/api/admin/stats", headers={"X-Admin-Key": "x"}).status_code == 403

        monkeypatch.setenv("ADMIN_API_KEY", "stats-secret-key")
        assert client.get("/api/admin/stats").status_code == 401
        assert client.get("/api/admin/stats", headers={"X-Admin-Key": "wrong"}).status_code == 401

        now = datetime.now(timezone.utc)
        old_ts = (now - timedelta(days=15)).isoformat()
        recent_ts = (now - timedelta(days=2)).isoformat()

        # Old events (> 7 days)
        save_analytics_event(
            event_name="calculate_success", source="google", session_id="old-1", created_at=old_ts, db_path=db_path
        )
        save_analytics_event(
            event_name="calculate_success", source="google", session_id="old-2", created_at=old_ts, db_path=db_path
        )
        # Recent events (<= 7 days)
        save_analytics_event(
            event_name="calculate_success", source="facebook", session_id="rec-1", created_at=recent_ts, db_path=db_path
        )
        save_analytics_event(
            event_name="calculate_success", source="facebook", session_id="rec-2", created_at=recent_ts, db_path=db_path
        )
        save_analytics_event(
            event_name="lead_submitted", source="facebook", session_id="rec-1", created_at=recent_ts, db_path=db_path
        )

        res = client.get("/api/admin/stats", headers={"X-Admin-Key": "stats-secret-key"})
        assert res.status_code == 200
        body = res.json()

        # Last 7 days: 2 calc, 1 lead -> 50.0% conversion, 2 unique sessions
        l7 = body["last_7_days"]
        assert l7["total_events"] == 3
        assert l7["unique_sessions"] == 2
        assert l7["events"]["calculate_success"] == 2
        assert l7["events"]["lead_submitted"] == 1
        assert l7["calculate_to_lead_conversion_pct"] == 50.0
        assert l7["top_sources"][0] == {"source": "facebook", "count": 3}

        # All time: 4 calc, 1 lead -> 25.0% conversion, 4 unique sessions
        all_t = body["all_time"]
        assert all_t["total_events"] == 5
        assert all_t["unique_sessions"] == 4
        assert all_t["events"]["calculate_success"] == 4
        assert all_t["events"]["lead_submitted"] == 1
        assert all_t["calculate_to_lead_conversion_pct"] == 25.0

        # Direct storage helper with zero calc events avoids ZeroDivisionError
        empty_stats = get_analytics_stats(db_path=tmp_path / "empty.db", now_utc=now)
        assert empty_stats["all_time"]["calculate_to_lead_conversion_pct"] == 0.0

    def test_ga4_script_injected_only_when_valid_measurement_id_set(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("GA4_MEASUREMENT_ID", "")
        res_off = client.get("/")
        assert res_off.status_code == 200
        assert "googletagmanager.com/gtag/js" not in res_off.text

        monkeypatch.setenv("GA4_MEASUREMENT_ID", "<script>alert(1)</script>")
        res_bad = client.get("/")
        assert "googletagmanager.com/gtag/js" not in res_bad.text
        assert "alert(1)" not in res_bad.text

        monkeypatch.setenv("GA4_MEASUREMENT_ID", "G-ABC1234567")
        res_on = client.get("/")
        assert res_on.status_code == 200
        assert "https://www.googletagmanager.com/gtag/js?id=G-ABC1234567" in res_on.text
        assert "gtag('config', 'G-ABC1234567')" in res_on.text
