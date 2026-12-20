"""SQLite persistence and optional Telegram alerts for broker quote leads."""

from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

from backend.ai.advisor import load_dotenv_file

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_DB_PATH = PROJECT_ROOT / "database" / "leads.db"

_NON_DIGIT_RE = re.compile(r"\D+")
_GE_MOBILE_RE = re.compile(r"^(?:995)?(5\d{8})$")
_E164_CLEAN_RE = re.compile(r"[\s\-().]+")
_E164_INTL_RE = re.compile(r"^\+([1-9]\d{7,14})$")

CONTACT_CHANNEL_LABELS: dict[str, str] = {
    "whatsapp": "WhatsApp",
    "phone": "ზარი",
    "telegram": "Telegram",
}

ANALYTICS_EVENTS_ALLOWLIST: tuple[str, ...] = (
    "page_view",
    "smart_fill",
    "calculate_success",
    "max_bid_success",
    "recommend_success",
    "compare_add",
    "compare_open",
    "share_whatsapp",
    "pdf_export",
    "lead_cta_open",
    "lead_submitted",
)
_ANALYTICS_EVENTS_SET = frozenset(ANALYTICS_EVENTS_ALLOWLIST)
_SOURCE_RE = re.compile(r"[^a-zA-Z0-9._-]+")
_SESSION_ID_RE = re.compile(r"[^a-zA-Z0-9_-]+")


def normalize_event_name(event_name: str) -> str:
    """Validate an analytics event name against the strict allowlist."""
    cleaned = str(event_name or "").strip().lower()
    if cleaned not in _ANALYTICS_EVENTS_SET:
        raise ValueError(f"უცნობი ან აკრძალული ივენთი: {event_name!r}")
    return cleaned


def normalize_source(source: str | None) -> str:
    """Normalize a UTM source label, defaulting to ``direct``."""
    raw = _SOURCE_RE.sub("", str(source or "").strip().lower())
    return raw[:64] if raw else "direct"


def extract_referrer_domain(referrer: str | None) -> str | None:
    """Extract only the hostname/domain from a referrer URL or domain string."""
    raw = str(referrer or "").strip()
    if not raw:
        return None
    candidate = raw if "://" in raw else f"https://{raw}"
    try:
        host = (urlparse(candidate).hostname or "").strip().lower()
    except ValueError:
        return None
    if host.startswith("www."):
        host = host[4:]
    return host[:120] if host else None


def normalize_session_id(session_id: str | None) -> str | None:
    """Sanitize anonymous browser session identifier."""
    cleaned = _SESSION_ID_RE.sub("", str(session_id or "").strip())
    return cleaned[:64] if cleaned else None


def normalize_contact_channel(channel: str | None) -> str:
    """Validate and normalize preferred broker contact channel."""
    cleaned = str(channel or "whatsapp").strip().lower()
    if not cleaned:
        return "whatsapp"
    if cleaned not in CONTACT_CHANNEL_LABELS:
        raise ValueError(
            "არასწორი საკონტაქტო არხი. დაშვებულია: whatsapp, phone, telegram."
        )
    return cleaned


def normalize_georgian_phone(phone: str) -> str:
    """Validate and normalize a Georgian mobile or international E.164 phone number."""
    raw = str(phone or "").strip()
    digits = _NON_DIGIT_RE.sub("", raw)
    ge_match = _GE_MOBILE_RE.match(digits)
    if ge_match:
        return f"+995{ge_match.group(1)}"
    compact = _E164_CLEAN_RE.sub("", raw)
    intl_match = _E164_INTL_RE.match(compact)
    if intl_match:
        return f"+{intl_match.group(1)}"
    raise ValueError(
        "მიუთითეთ სწორი ნომერი (მაგ: 599123456, +995599123456 ან საერთაშორისო +15551234567)."
    )


def _resolve_db_path(db_path: Path | str | None = None) -> Path:
    return Path(db_path) if db_path is not None else DEFAULT_DB_PATH


def init_leads_db(db_path: Path | str | None = None) -> Path:
    """Ensure the SQLite database file, ``leads`` table, and migrations exist."""
    path = _resolve_db_path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(path) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS leads (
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
                lot_url TEXT,
                vin TEXT,
                consent_accepted INTEGER NOT NULL,
                client_ip TEXT
            )
            """
        )
        columns = {row[1] for row in conn.execute("PRAGMA table_info(leads)").fetchall()}
        if "contact_channel" not in columns:
            conn.execute(
                "ALTER TABLE leads ADD COLUMN contact_channel TEXT NOT NULL DEFAULT 'whatsapp'"
            )
        if "lot_url" not in columns:
            conn.execute("ALTER TABLE leads ADD COLUMN lot_url TEXT")
        if "vin" not in columns:
            conn.execute("ALTER TABLE leads ADD COLUMN vin TEXT")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS analytics_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at TEXT NOT NULL,
                event_name TEXT NOT NULL,
                source TEXT NOT NULL DEFAULT 'direct',
                referrer TEXT,
                meta_json TEXT,
                session_id TEXT
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_analytics_created_at ON analytics_events (created_at)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_analytics_event_name ON analytics_events (event_name)"
        )
        conn.commit()
    return path


def save_lead(
    data: dict[str, Any],
    *,
    db_path: Path | str | None = None,
) -> dict[str, Any]:
    """Persist a validated lead record to SQLite and return the stored row."""
    path = init_leads_db(db_path)
    created_at = datetime.now(timezone.utc).isoformat()
    consent_int = 1 if data.get("consent_accepted") else 0
    contact_channel = normalize_contact_channel(data.get("contact_channel"))

    with sqlite3.connect(path) as conn:
        cursor = conn.execute(
            """
            INSERT INTO leads (
                created_at, name, phone, comment, contact_channel,
                make, model, year, engine_cc, fuel_type,
                auction, bid_usd, target_budget_usd, estimated_total_usd,
                us_state, lot_url, vin, consent_accepted, client_ip
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                created_at,
                data["name"],
                data["phone"],
                data.get("comment") or None,
                contact_channel,
                data.get("make") or None,
                data.get("model") or None,
                data.get("year"),
                data.get("engine_cc"),
                data.get("fuel_type") or None,
                data.get("auction") or None,
                data.get("bid_usd"),
                data.get("target_budget_usd"),
                data.get("estimated_total_usd"),
                data.get("us_state") or None,
                data.get("lot_url") or None,
                data.get("vin") or None,
                consent_int,
                data.get("client_ip") or None,
            ),
        )
        lead_id = cursor.lastrowid
        conn.commit()

    return {
        "id": lead_id,
        "created_at": created_at,
        "name": data["name"],
        "phone": data["phone"],
        "comment": data.get("comment") or None,
        "contact_channel": contact_channel,
        "make": data.get("make") or None,
        "model": data.get("model") or None,
        "year": data.get("year"),
        "engine_cc": data.get("engine_cc"),
        "fuel_type": data.get("fuel_type") or None,
        "auction": data.get("auction") or None,
        "bid_usd": data.get("bid_usd"),
        "target_budget_usd": data.get("target_budget_usd"),
        "estimated_total_usd": data.get("estimated_total_usd"),
        "us_state": data.get("us_state") or None,
        "lot_url": data.get("lot_url") or None,
        "vin": data.get("vin") or None,
        "consent_accepted": bool(consent_int),
        "client_ip": data.get("client_ip") or None,
    }


def list_leads(
    *,
    limit: int = 100,
    db_path: Path | str | None = None,
) -> list[dict[str, Any]]:
    """Return the most recent leads from SQLite (newest first)."""
    path = init_leads_db(db_path)
    safe_limit = max(1, min(int(limit), 500))
    with sqlite3.connect(path) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT * FROM leads ORDER BY id DESC LIMIT ?",
            (safe_limit,),
        ).fetchall()

    results: list[dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        item["consent_accepted"] = bool(item["consent_accepted"])
        item["contact_channel"] = item.get("contact_channel") or "whatsapp"
        results.append(item)
    return results


def send_telegram_notification(
    lead: dict[str, Any],
    *,
    client: httpx.Client | None = None,
    timeout: float = 4.0,
) -> bool:
    """Best-effort Telegram bot alert for a new lead. Never raises or leaks tokens."""
    load_dotenv_file()
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        return False

    car_label = " ".join(
        str(x) for x in (lead.get("year"), lead.get("make"), lead.get("model")) if x
    ) or "არ არის მითითებული"
    channel_key = normalize_contact_channel(lead.get("contact_channel"))
    channel_label = CONTACT_CHANNEL_LABELS[channel_key]

    lines = [
        f"ახალი ლიდი #{lead.get('id')} — AUTO DEAL CHECK",
        f"სახელი: {lead.get('name')}",
        f"ტელეფონი: {lead.get('phone')}",
        f"საკონტაქტო არხი: {channel_label}",
        f"ავტომობილი: {car_label}",
    ]
    if lead.get("estimated_total_usd") is not None:
        lines.append(f"სავარაუდო ჯამი: ${float(lead['estimated_total_usd']):,.0f}")
    if lead.get("bid_usd") is not None:
        lines.append(f"ბიდი: ${float(lead['bid_usd']):,.0f}")
    if lead.get("us_state"):
        lines.append(f"შტატი: {lead.get('us_state')}")
    if lead.get("vin"):
        lines.append(f"VIN: {lead.get('vin')}")
    if lead.get("lot_url"):
        lines.append(f"ლოტის ბმული: {lead.get('lot_url')}")
    if lead.get("comment"):
        lines.append(f"კომენტარი: {lead.get('comment')}")

    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = {"chat_id": chat_id, "text": "\n".join(lines)}

    try:
        if client is not None:
            response = client.post(url, json=payload, timeout=timeout)
        else:
            with httpx.Client(timeout=timeout) as http_client:
                response = http_client.post(url, json=payload)
        response.raise_for_status()
        return True
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("Telegram lead notification failed: %s", type(exc).__name__)
        return False


def save_analytics_event(
    *,
    event_name: str,
    source: str | None = None,
    referrer: str | None = None,
    meta: dict[str, Any] | None = None,
    session_id: str | None = None,
    created_at: str | None = None,
    db_path: Path | str | None = None,
) -> int:
    """Persist an allowlisted funnel analytics event to SQLite."""
    clean_event = normalize_event_name(event_name)
    clean_source = normalize_source(source)
    clean_referrer = extract_referrer_domain(referrer)
    clean_session = normalize_session_id(session_id)
    ts = created_at or datetime.now(timezone.utc).isoformat()

    meta_json: str | None = None
    if meta:
        serialized = json.dumps(meta, ensure_ascii=False, separators=(",", ":"))
        meta_json = serialized[:2000]

    path = init_leads_db(db_path)
    with sqlite3.connect(path) as conn:
        cursor = conn.execute(
            """
            INSERT INTO analytics_events (
                created_at, event_name, source, referrer, meta_json, session_id
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (ts, clean_event, clean_source, clean_referrer, meta_json, clean_session),
        )
        event_id = int(cursor.lastrowid)
        conn.commit()
    return event_id


def _aggregate_events_window(
    conn: sqlite3.Connection,
    *,
    since_iso: str | None = None,
) -> dict[str, Any]:
    where = "WHERE created_at >= ?" if since_iso is not None else ""
    params: tuple[Any, ...] = (since_iso,) if since_iso is not None else ()

    counts: dict[str, int] = {name: 0 for name in ANALYTICS_EVENTS_ALLOWLIST}
    for event_name, cnt in conn.execute(
        f"SELECT event_name, COUNT(*) FROM analytics_events {where} GROUP BY event_name",
        params,
    ).fetchall():
        if event_name in counts:
            counts[event_name] = int(cnt)

    total_events = int(
        conn.execute(f"SELECT COUNT(*) FROM analytics_events {where}", params).fetchone()[0]
    )

    session_where = (
        f"{where} AND session_id IS NOT NULL AND session_id != ''"
        if since_iso is not None
        else "WHERE session_id IS NOT NULL AND session_id != ''"
    )
    unique_sessions = int(
        conn.execute(
            f"SELECT COUNT(DISTINCT session_id) FROM analytics_events {session_where}",
            params,
        ).fetchone()[0]
    )

    top_sources = [
        {"source": str(src), "count": int(cnt)}
        for src, cnt in conn.execute(
            f"""
            SELECT source, COUNT(*) AS cnt
            FROM analytics_events
            {where}
            GROUP BY source
            ORDER BY cnt DESC, source ASC
            LIMIT 10
            """,
            params,
        ).fetchall()
    ]

    calc_count = counts["calculate_success"]
    lead_count = counts["lead_submitted"]
    conversion_pct = round((lead_count / calc_count) * 100.0, 2) if calc_count > 0 else 0.0

    decode_where = (
        "WHERE event_name = 'smart_fill' AND created_at >= ?"
        if since_iso is not None
        else "WHERE event_name = 'smart_fill'"
    )
    decode_source_layers: dict[str, int] = {}
    for (raw_meta,) in conn.execute(
        f"SELECT meta_json FROM analytics_events {decode_where}",
        params,
    ).fetchall():
        layer = "unknown"
        if raw_meta:
            try:
                parsed_meta = json.loads(raw_meta)
                if isinstance(parsed_meta, dict) and parsed_meta.get("source_layer"):
                    layer = str(parsed_meta["source_layer"]).strip().lower()[:32]
            except ValueError:
                pass
        decode_source_layers[layer] = decode_source_layers.get(layer, 0) + 1

    return {
        "total_events": total_events,
        "unique_sessions": unique_sessions,
        "events": counts,
        "top_sources": top_sources,
        "decode_source_layers": decode_source_layers,
        "calculate_to_lead_conversion_pct": conversion_pct,
    }


def get_analytics_stats(
    *,
    db_path: Path | str | None = None,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Return last-7-days and all-time funnel aggregations from SQLite."""
    path = init_leads_db(db_path)
    now = now_utc if now_utc is not None else datetime.now(timezone.utc)
    cutoff_7d = (now - timedelta(days=7)).isoformat()

    with sqlite3.connect(path) as conn:
        last_7_days = _aggregate_events_window(conn, since_iso=cutoff_7d)
        all_time = _aggregate_events_window(conn, since_iso=None)

    return {
        "generated_at": now.isoformat(),
        "last_7_days": last_7_days,
        "all_time": all_time,
    }
