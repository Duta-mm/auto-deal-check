"""SQLite persistence and optional Telegram alerts for broker quote leads."""

from __future__ import annotations

import logging
import os
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from backend.ai.advisor import load_dotenv_file

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_DB_PATH = PROJECT_ROOT / "database" / "leads.db"

_NON_DIGIT_RE = re.compile(r"\D+")
_GE_MOBILE_RE = re.compile(r"^(?:995)?(5\d{8})$")

CONTACT_CHANNEL_LABELS: dict[str, str] = {
    "whatsapp": "WhatsApp",
    "phone": "ზარი",
    "telegram": "Telegram",
}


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
    """Validate and normalize a Georgian mobile phone number to ``+9955XXXXXXXX``."""
    digits = _NON_DIGIT_RE.sub("", str(phone or ""))
    match = _GE_MOBILE_RE.match(digits)
    if not match:
        raise ValueError(
            "მიუთითეთ სწორი ქართული მობილური ნომერი (მაგ: +995599123456 ან 599123456)."
        )
    return f"+995{match.group(1)}"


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
                us_state, consent_accepted, client_ip
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
