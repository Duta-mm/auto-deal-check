"""AI Deal Advisor combining Gemini multimodal analysis with rule-based fallback."""

from __future__ import annotations

import copy
import json
import logging
import os
import re
import threading
import time
from pathlib import Path
from typing import Any

import httpx

from backend.auctions.decoder import estimate_repair_from_damage

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
DOTENV_PATH = PROJECT_ROOT / ".env"

DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"
_LEGACY_GEMINI_MODELS: frozenset[str] = frozenset({"gemini-2.5-flash"})
GEMINI_API_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
AIPLATFORM_GEMINI_API_URL = (
    "https://aiplatform.googleapis.com/v1/publishers/google/models/{model}:generateContent"
)
GEMINI_TIMEOUT_SECONDS = 15.0

MAX_IMAGES = 3
MAX_IMAGE_BASE64_LEN = 6_000_000  # ~4.5 MB decoded image
ALLOWED_IMAGE_MIME_TYPES: frozenset[str] = frozenset(
    {"image/jpeg", "image/jpg", "image/png", "image/webp"}
)

AI_CACHE_TTL_SECONDS = 3600.0  # 1 hour
_ai_cache_lock = threading.Lock()
_ai_cache: dict[tuple[Any, ...], tuple[float, dict[str, Any]]] = {}


def clear_ai_cache() -> None:
    """Clear the in-memory AI review cache."""
    with _ai_cache_lock:
        _ai_cache.clear()


def _build_ai_cache_key(
    car_data: dict[str, Any],
    calculation_result: dict[str, Any],
    listing_notes: str,
    has_api_key: bool,
) -> tuple[Any, ...]:
    customs = calculation_result.get("customs") or {}
    make = str(car_data.get("make") or "").strip().lower()
    model = str(car_data.get("model") or "").strip().lower()
    year = int(car_data.get("model_year") or customs.get("model_year") or 0)
    age = int(customs.get("vehicle_age_years") or 0)
    fuel = str(customs.get("fuel_type") or car_data.get("fuel_type") or "").strip().lower()
    hammer = float(((calculation_result.get("hammer_price") or {}).get("usd")) or 0.0)
    customs_usd = float(((calculation_result.get("customs_total") or {}).get("usd")) or 0.0)
    landed_usd = float((((calculation_result.get("landed_total") or {}).get("mid") or {}).get("usd")) or 0.0)
    damage_type = str(car_data.get("damage_type") or "").strip().lower()
    notes = str(listing_notes or "").strip().lower()
    flags = (
        bool(car_data.get("is_clean_title")),
        bool(car_data.get("is_operable", True)),
        bool(customs.get("is_right_hand_drive") or car_data.get("is_right_hand_drive")),
        bool(customs.get("is_converted_steering") or car_data.get("is_converted_steering")),
        bool(car_data.get("airbags_deployed")),
    )
    return (
        make,
        model,
        year,
        age,
        fuel,
        round(hammer),
        round(customs_usd),
        round(landed_usd),
        damage_type,
        flags,
        notes,
        has_api_key,
    )

_RISK_LEVELS = frozenset({"low", "medium", "high"})
_DATA_URL_RE = re.compile(r"^data:([^;]+);base64,(.+)$", re.DOTALL | re.IGNORECASE)

# Tbilisi realistic base repair line items by damage zone (min_usd, max_usd, note)
_ZONE_REPAIR_ITEMS: dict[str, tuple[list[tuple[str, int, int, str]], list[str]]] = {
    "front_end": (
        [
            ("წინა ბამპერი + ცხაურა (შეღებვით)", 280, 480, "ხილული"),
            ("წინა ფარები (1–2 ცალი)", 250, 550, "ხილული"),
            ("კაპოტი + წინა ფრთა (სათუნუქე/შეღებვა)", 320, 620, "ხილული"),
            ("რადიატორის სამაგრი / ეკრანი (მონტაჟი)", 220, 450, "სავარაუდო"),
        ],
        [
            "რადიატორი, კონდენციონერის რადიატორი ან ქულერი შესაძლოა დაზიანებული იყოს.",
            "პარკინგ სენსორები, რადარი/კამერა და კაბელების კვანძი.",
            "წინა ლონჟერონის გეომეტრია და გასწორების საჭიროება.",
        ],
    ),
    "rear_end": (
        [
            ("უკანა ბამპერი + აბსორბერი (შეღებვით)", 250, 430, "ხილული"),
            ("საბარგულის კარი / უკანა პანელი", 300, 560, "ხილული"),
            ("უკანა ფარი / სტოპ-ფარი", 150, 340, "ხილული"),
            ("უკანა პანელის გასწორება და შეღებვა", 200, 380, "სავარაუდო"),
        ],
        [
            "უკანა ხედვის კამერა და ბრმა ზონის რადარები.",
            "საბარგულის იატაკის დეფორმაცია და წყლის შეჟონვის რისკი.",
            "მაყუჩის სამაგრები და უკანა სავალი ნაწილი.",
        ],
    ),
    "side_impact": (
        [
            ("კარი / კარები (ჩანაცვლება ან გასწორება + შეღებვა)", 380, 720, "ხილული"),
            ("გვერდითი ფრთა / ზღურბლი (შეღებვით)", 260, 500, "ხილული"),
            ("სარკე / მოლდინგები / საკეტები", 120, 260, "ხილული"),
            ("მოსაზღვრე პანელების ფერში გადასვლა", 150, 280, "სავარაუდო"),
        ],
        [
            "B-საყრდენის (დგარის) და ზღურბლის შიდა გეომეტრია.",
            "გვერდითი და ფარდა აირბაგებისა და სენსორების მდგომარეობა.",
            "დისკის, ბერკეტის ან ამორტიზატორის დაზიანება.",
        ],
    ),
    "minor_cosmetic": (
        [
            ("ბამპერის/პანელის ლოკალური შეღებვა", 180, 320, "ხილული"),
            ("პლასტმასის სამაგრები და წვრილი დეტალები", 60, 140, "სავარაუდო"),
            ("პოლირება და კოსმეტიკური გასწორება", 80, 160, "სავარაუდო"),
        ],
        [
            "ბამპერის ქვედა აბსორბერი ან პარკინგ სენსორი.",
            "ფერის ზუსტი შეხამება მარგალიტისფერ/მეტალიკ საღებავებზე.",
        ],
    ),
    "heavy_structural": (
        [
            ("სტრუქტურული გასწორება სტენდზე (გეომეტრია)", 650, 1200, "სავარაუდო"),
            ("კუზაოს ძირითადი პანელების შეცვლა/შეღებვა", 700, 1400, "ხილული"),
            ("სავალი ნაწილისა და საყრდენების აღდგენა", 450, 950, "სავარაუდო"),
            ("ელექტროობისა და სენსორების დიაგნოსტიკა/აღდგენა", 300, 700, "სავარაუდო"),
        ],
        [
            "ჩარჩოს/ლონჟერონის ფარული დეფორმაცია და უსაფრთხოების ზონების დაკარგვა.",
            "სალონის გაყვანილობის, მართვის ბლოკების ან კოროზიის რისკი.",
            "ძრავისა და გადაცემათა კოლოფის სამაგრების დაზიანება.",
        ],
    ),
    "flood": (
        [
            ("სალონის სრული დაშლა, გაშრობა და დეზინფექცია", 350, 600, "ხილული"),
            ("სალონის ელექტროობისა და კონექტორების გაწმენდა", 400, 900, "სავარაუდო"),
            ("სითხეების, ზეთებისა და ფილტრების სრული შეცვლა", 250, 450, "სავარაუდო"),
            ("დაზიანებული ბლოკების/სენსორების შეცვლა", 500, 1200, "სავარაუდო"),
        ],
        [
            "მაღალი ვოლტაჟის ბატარეისა და ინვერტორის კოროზია (ჰიბრიდ/EV-ზე).",
            "ძრავის ჰიდროდარტყმა და გადაცემათა კოლოფში წყლის მოხვედრა.",
            "გრძელვადიანი ჟანგი და ელექტროობის მოულოდნელი გაუმართაობა.",
        ],
    ),
}


def _has_real_damage_evidence(
    car_data: dict[str, Any],
    listing_notes: str,
    has_images: bool,
) -> bool:
    """Return True only when user provided photos, listing notes, or an explicit damage zone."""
    if has_images:
        return True
    if str(listing_notes or "").strip():
        return True
    dt = str(car_data.get("damage_type") or "").strip().lower()
    if dt in _ZONE_REPAIR_ITEMS:
        return True
    if bool(car_data.get("airbags_deployed")):
        return True
    return False


def _detect_damage_zone(car_data: dict[str, Any], listing_notes: str) -> str:
    notes = (listing_notes or "").lower()
    if any(k in notes for k in ("water", "flood", "წყალ", "დატბორ")):
        return "flood"
    if any(k in notes for k in ("rollover", "frame", "biohazard", "burn", "fire", "undercarriage", "ჩარჩო", "ამოყირ")):
        return "heavy_structural"
    if any(k in notes for k in ("rear", "უკანა")):
        return "rear_end"
    if any(k in notes for k in ("side", "door", "გვერდით")):
        return "side_impact"
    if any(k in notes for k in ("front", "წინა")):
        return "front_end"
    if any(k in notes for k in ("minor", "dent", "scratch", "hail", "კოსმეტ", "ნაკაწრ")):
        return "minor_cosmetic"

    dt = str(car_data.get("damage_type") or "").strip().lower()
    if dt in _ZONE_REPAIR_ITEMS:
        return dt
    if dt == "none":
        return "none"
    return "unknown"


def _build_rule_based_repair_breakdown(
    car_data: dict[str, Any],
    calculation_result: dict[str, Any],
    listing_notes: str,
    *,
    has_images: bool = False,
) -> dict[str, Any] | None:
    if not _has_real_damage_evidence(car_data, listing_notes, has_images):
        return None
    zone = _detect_damage_zone(car_data, listing_notes)
    repair_mid = float(((calculation_result.get("repair") or {}).get("mid") or {}).get("usd") or 0.0)
    if zone in {"none", "unknown"} and repair_mid <= 0:
        return None
    if zone == "unknown":
        zone = "front_end"

    # Reuse realistic brand multiplier if calculator already computed it
    rb = (calculation_result.get("repair") or {}).get("breakdown") or {}
    mult = float(rb.get("brand_multiplier") or 1.0)
    mult = max(0.85, min(mult, 2.2))

    can_mark_visible = bool(has_images or str(listing_notes or "").strip())
    raw_items, hidden_risks = _ZONE_REPAIR_ITEMS.get(zone, _ZONE_REPAIR_ITEMS["front_end"])
    items: list[dict[str, Any]] = []
    for part, mn, mx, note in raw_items:
        safe_note = note if can_mark_visible else ("სავარაუდო" if "ხილულ" in note else note)
        items.append(
            {
                "part": part,
                "min_usd": int(round((mn * mult) / 10.0) * 10),
                "max_usd": int(round((mx * mult) / 10.0) * 10),
                "note": safe_note,
            }
        )

    airbags = bool(car_data.get("airbags_deployed")) or any(
        k in (listing_notes or "").lower() for k in ("airbag", "აირბაგ", "srs")
    )
    if airbags and len(items) < 6:
        items.append(
            {
                "part": "აირბაგების აღდგენა + SRS ბლოკის პროგრამირება",
                "min_usd": int(round((450 * mult) / 10.0) * 10),
                "max_usd": int(round((850 * mult) / 10.0) * 10),
                "note": "სავარაუდო",
            }
        )

    if not bool(car_data.get("is_operable", True)) and len(items) < 6:
        items.append(
            {
                "part": "დიაგნოსტიკა და სავალი/ძრავის აღდგენა (არამუშა)",
                "min_usd": int(round((300 * mult) / 10.0) * 10),
                "max_usd": int(round((700 * mult) / 10.0) * 10),
                "note": "სავარაუდო",
            }
        )

    total_min = sum(int(i["min_usd"]) for i in items)
    total_max = sum(int(i["max_usd"]) for i in items)
    return {
        "items": items[:6],
        "estimated_total_min_usd": total_min,
        "estimated_total_max_usd": total_max,
        "hidden_risks": list(hidden_risks[:3]),
    }


def _normalize_repair_breakdown(raw: Any, *, allow_visible: bool = True) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    raw_items = raw.get("items")
    if not isinstance(raw_items, list) or not raw_items:
        return None

    items: list[dict[str, Any]] = []
    for entry in raw_items[:6]:
        if not isinstance(entry, dict):
            continue
        part = str(entry.get("part") or "").strip()
        if not part:
            continue
        try:
            mn = max(0, int(round(float(entry.get("min_usd") or 0))))
            mx = max(mn, int(round(float(entry.get("max_usd") or mn))))
        except (TypeError, ValueError):
            continue
        note = str(entry.get("note") or "სავარაუდო").strip()[:60]
        if not allow_visible and "ხილულ" in note:
            note = "სავარაუდო"
        items.append({"part": part[:120], "min_usd": mn, "max_usd": mx, "note": note})

    if not items:
        return None

    calc_min = sum(i["min_usd"] for i in items)
    calc_max = sum(i["max_usd"] for i in items)
    try:
        total_min = max(0, int(round(float(raw.get("estimated_total_min_usd") or calc_min))))
    except (TypeError, ValueError):
        total_min = calc_min
    try:
        total_max = max(total_min, int(round(float(raw.get("estimated_total_max_usd") or calc_max))))
    except (TypeError, ValueError):
        total_max = max(total_min, calc_max)

    hidden_risks = [
        str(x).strip()[:200]
        for x in (raw.get("hidden_risks") or [])
        if str(x).strip()
    ][:3]

    return {
        "items": items,
        "estimated_total_min_usd": total_min,
        "estimated_total_max_usd": total_max,
        "hidden_risks": hidden_risks,
    }


def load_dotenv_file(dotenv_path: Path = DOTENV_PATH) -> None:
    """Load key=value pairs from a local ``.env`` file without overriding env vars."""
    if not dotenv_path.is_file():
        return
    try:
        content = dotenv_path.read_text(encoding="utf-8-sig")
    except OSError:
        return

    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if not key:
            continue
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
            value = value[1:-1]
        os.environ.setdefault(key, value)


def _get_gemini_config() -> tuple[str, str]:
    load_dotenv_file()
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    model = os.environ.get("GEMINI_MODEL", DEFAULT_GEMINI_MODEL).strip() or DEFAULT_GEMINI_MODEL
    if model in _LEGACY_GEMINI_MODELS:
        model = DEFAULT_GEMINI_MODEL
    return api_key, model


def normalize_images(images: list[dict[str, Any]] | None) -> list[dict[str, str]]:
    """Validate and normalize up to 3 base64-encoded image attachments."""
    if not images:
        return []
    if len(images) > MAX_IMAGES:
        raise ValueError(f"მაქსიმუმ {MAX_IMAGES} ფოტოს ატვირთვაა დაშვებული.")

    normalized: list[dict[str, str]] = []
    for idx, item in enumerate(images, start=1):
        raw_data = str(item.get("data_base64") or item.get("data") or "").strip()
        raw_mime = str(item.get("mime_type") or "").strip().lower()

        match = _DATA_URL_RE.match(raw_data)
        if match:
            if not raw_mime:
                raw_mime = match.group(1).strip().lower()
            raw_data = match.group(2).strip()

        if raw_mime == "image/jpg":
            raw_mime = "image/jpeg"

        if raw_mime not in ALLOWED_IMAGE_MIME_TYPES:
            raise ValueError(
                f"ფოტო #{idx}: მხარდაჭერილია მხოლოდ JPEG, PNG და WebP ფორმატები."
            )
        if not raw_data:
            raise ValueError(f"ფოტო #{idx}: ცარიელი გამოსახულება.")
        if len(raw_data) > MAX_IMAGE_BASE64_LEN:
            raise ValueError(f"ფოტო #{idx}: ფაილის ზომა აჭარბებს დაშვებულ ლიმიტს.")

        normalized.append({"mime_type": raw_mime, "data": raw_data})

    return normalized


def _build_rule_based_analysis(
    car_data: dict[str, Any],
    calculation_result: dict[str, Any],
    market_comparison: dict[str, Any],
    listing_notes: str,
    normalized_images: list[dict[str, str]],
) -> dict[str, Any]:
    customs = calculation_result.get("customs", {})
    shipping = calculation_result.get("shipping", {})
    repair = calculation_result.get("repair", {})
    all_in = calculation_result.get("all_in_total", {})
    landed = calculation_result.get("landed_total", {})
    customs_total = calculation_result.get("customs_total", {})

    age = int(customs.get("vehicle_age_years", 0) or 0)
    fuel = str(customs.get("fuel_type") or car_data.get("fuel_type") or "petrol").lower()
    is_rhd = bool(customs.get("is_right_hand_drive") or car_data.get("is_right_hand_drive"))
    is_converted = bool(customs.get("is_converted_steering") or car_data.get("is_converted_steering"))
    is_clean = bool(car_data.get("is_clean_title"))
    is_operable = bool(car_data.get("is_operable", True))
    repair_mid = float(((repair.get("mid") or {}).get("usd")) or 0.0)
    all_in_mid = float(((all_in.get("mid") or {}).get("usd")) or 0.0)
    landed_mid = float(((landed.get("mid") or {}).get("usd")) or 0.0)
    customs_usd = float(customs_total.get("usd") or 0.0)
    customs_share = (customs_usd / landed_mid) if landed_mid > 0 else 0.0
    heavy_customs = (age > 6 and fuel != "electric") or customs_share >= 0.30

    verdict = str(market_comparison.get("verdict") or "no_market_data")
    savings_usd = market_comparison.get("savings_usd")
    savings_pct = market_comparison.get("savings_pct")

    damage_assessment = estimate_repair_from_damage(listing_notes)

    score = 0
    pros: list[str] = []
    # Store (priority, message) so the most critical 4 risks always survive truncation.
    ranked_risks: list[tuple[int, str]] = []

    def add_risk(priority: int, message: str) -> None:
        ranked_risks.append((priority, message))

    # Market verdict signals
    if verdict == "great_deal":
        score -= 1
        pros.append(
            f"კარგი დანაზოგი: ~${abs(float(savings_usd or 0)):,.0f} ({savings_pct}%) ქართულ ბაზართან შედარებით."
        )
    elif verdict == "borderline":
        score += 1
        add_risk(
            6,
            f"ზღვრული დანაზოგი ({savings_pct}%): მცირე ფარულმა რემონტმაც შეიძლება მოგება გააქროს.",
        )
    elif verdict == "overpriced":
        score += 2
        add_risk(5, "ჩამოყვანის ჯამი ქართულ საბაზრო ფასს უახლოვდება ან აჭარბებს.")

    # Title & drivability
    if is_clean:
        score -= 1
        pros.append("Clean Title — უფრო მარტივი გადაყიდვა და ნაკლები ფარული დაზიანების რისკი.")
    else:
        score += 1
        add_risk(
            7,
            "Salvage Title — გადაყიდვისას მოთხოვნა/ფასი შედარებით დაბალია და ისტორია შესამოწმებელია.",
        )

    if not is_operable:
        score += 2
        add_risk(
            4,
            "არამუშა (Inoperable) — ემატება ევაკუატორის ხარჯი და იზრდება ძრავის/კოლოფის რისკი.",
        )

    # 2026 Customs Law No. 1477 factors
    if fuel == "electric":
        if is_rhd or is_converted:
            score += 2
            add_risk(
                2,
                "მარჯვენა/გადატანილი საჭე EV-ზე — ემატება ფიქსირებული 3,000 ₾ აქციზი და დაბალი ლიკვიდობა.",
            )
        else:
            score -= 1
            pros.append("ელექტრომობილი (LHD) — აქციზი და იმპორტის გადასახადი 0 ₾-ია (მხოლოდ RS.ge 480 ₾).")
            add_risk(6, "შეამოწმე მაღალი ვოლტაჟის ბატარეის მდგომარეობა (SOH) და დამტენის ტიპი.")
    else:
        if age > 6:
            score += 2
            add_risk(
                3,
                f"2026 წლის კანონით 6 წელზე ძველია ({age} წ.) — მოქმედებს 3× გაზრდილი აქციზი (4.50 ₾/სმ³).",
            )
        elif fuel == "hybrid":
            pros.append("ჰიბრიდი ≤ 6 წელზე — მოქმედებს 60%-ით შემცირებული აქციზი (0.60 ₾/სმ³).")
        else:
            pros.append(f"ასაკი ≤ 6 წელი ({age} წ.) — სარგებლობს საბაზისო აქციზით (1.50 ₾/სმ³).")

        if fuel == "hybrid":
            add_risk(6, "ჰიბრიდის ელემენტისა და ინვერტორის რესურსი აუცილებლად გადაამოწმე.")
        elif fuel == "diesel":
            add_risk(6, "დიზელის ძრავზე ყურადღება მიაქციე DPF ფილტრისა და ინჟექტორების მდგომარეობას.")

        if is_rhd or is_converted:
            score += 2
            add_risk(
                2,
                "მარჯვენა/გადატანილი საჭე — სტანდარტული აქციზის 3× განაკვეთი და რთული გადაყიდვა.",
            )

    # Damage & repair signals
    if damage_assessment is not None:
        if damage_assessment.severity == "severe":
            score += 3
            add_risk(
                1,
                f"მძიმე დაზიანების ნიშანი ({damage_assessment.label}) — ფარული დაზიანების მაღალი ალბათობა.",
            )
        elif damage_assessment.severity == "medium":
            score += 1
            add_risk(
                5,
                f"აღწერაშია „{damage_assessment.label}“ — შეამოწმე ლონჟერონი, რადიატორები და აირბაგები.",
            )
        else:
            pros.append(f"მსუბუქი დაზიანება ({damage_assessment.label}) — სავარაუდოდ კოსმეტიკური ხარჯი.")

    if repair_mid >= 3000 or (all_in_mid > 0 and repair_mid / all_in_mid >= 0.25):
        score += 1
        add_risk(
            5,
            f"მაღალი სავარაუდო რემონტი (${repair_mid:,.0f}) — დაამატე მინიმუმ 20% ფინანსური ბუფერი.",
        )

    if customs_share >= 0.30:
        score += 2
        add_risk(
            2,
            f"მძიმე განბაჟება: შეადგენს ჩამოყვანის ღირებულების {customs_share * 100:.0f}%-ს (${customs_usd:,.0f}).",
        )

    if shipping.get("is_fallback_state"):
        add_risk(
            8,
            "აშშ-ის შტატისთვის გამოყენებულია სარეზერვო ტარიფი — გადაამოწმე ზუსტი შიდა გადაზიდვა.",
        )

    # Ensure concise, balanced lists
    if not pros:
        pros.append("ხარჯები სრულად არის დათვლილი 2026 წლის კანონითა და RS.ge 480 ₾ გაფორმებით.")
    if len(pros) < 2:
        pros.append("რემონტის ბიუჯეტი ცალკეა გამოყოფილი, რაც ამარტივებს მაქსიმალური ბიდის კონტროლს.")
    pros = pros[:3]

    ranked_risks.sort(key=lambda pair: pair[0])
    risks = [msg for _, msg in ranked_risks]
    if not risks:
        risks.append("აუქციონის ფოტოებზე ყოველთვის შეიძლება არ ჩანდეს ფარული მექანიკური დაზიანება.")
    if len(risks) < 2:
        risks.append("ტრანსპორტირების და საზღვაო ტარიფები შეიძლება შეიცვალოს სეზონის მიხედვით.")
    risks = risks[:4]

    if score >= 4:
        risk_level = "high"
        headline = "მაღალი რისკის გარიგება — ბიდამდე აუცილებელია დეტალური შემოწმება."
    elif score >= 2:
        risk_level = "medium"
        headline = "საშუალო რისკი — შეფასება მისაღებია, თუ ფარულ დაზიანებას გადაამოწმებ."
    else:
        risk_level = "low"
        headline = "დაბალი რისკის ვარიანტი — პარამეტრები საკმაოდ დაბალანსებულია."

    # Calibration: heavy customs (>= 30% of landed) or > 6 yr (3× excise) must never be "low".
    if heavy_customs and risk_level == "low":
        risk_level = "medium"
        headline = "საშუალო რისკი — განბაჟების წილი მაღალია (განიხილე 2020+ ანალოგი)."

    if verdict == "great_deal" and risk_level == "low":
        headline = "საინტერესო გარიგება დაბალი რისკით — შეგიძლია განიხილო ბიდი."
    elif verdict == "overpriced" and risk_level != "high":
        risk_level = "medium"
        headline = "ფასი არახელსაყრელია — ჯობია უფრო დაბალ ბიდზე დაელოდო ან ადგილზე ნახო."

    checklist = [
        "შეამოწმე VIN ისტორია (Carfax / AutoCheck) — წინა ავარიები, გარბენი და სერვისები.",
        "დაათვალიერე აირბაგების მდგომარეობა (გაშლილია თუ არა საჭე/ფარდა/სავარძლები) და პანელების ღრეჩოები.",
        "დაადასტურე Run & Drive სტატუსი და გადაამოწმე აუქციონზე ფოტოები/ვიდეო ძრავის ხმაზე.",
    ]

    photo_notes: str | None = None
    if normalized_images:
        photo_notes = (
            f"მიღებულია {len(normalized_images)} ფოტო. წინასწარი ვიზუალური AI ანალიზისთვის "
            "მიუთითეთ GEMINI_API_KEY (.env ფაილში). მანამდე ხელით გადაამოწმე ბამპერისა და კაპოტის "
            "ღრეჩოები, რადიატორების ჩარჩო, აირბაგები და საბურავების განლაგება. "
            "(შენიშვნა: ფოტო-შეფასება ყოველთვის წინასწარია.)"
        )

    repair_breakdown = _build_rule_based_repair_breakdown(
        car_data,
        calculation_result,
        listing_notes,
        has_images=bool(normalized_images),
    )

    return {
        "source": "rule_based",
        "risk_level": risk_level,
        "headline": headline,
        "pros": pros,
        "risks": risks,
        "checklist": checklist,
        "photo_notes": photo_notes,
        "repair_breakdown": repair_breakdown,
    }


def _build_gemini_prompt(
    car_data: dict[str, Any],
    calculation_result: dict[str, Any],
    market_comparison: dict[str, Any],
    listing_notes: str,
    image_count: int,
) -> str:
    summary = {
        "car": car_data,
        "totals_usd": {
            "hammer": calculation_result.get("hammer_price", {}).get("usd"),
            "auction_fees": calculation_result.get("auction_fees_total", {}).get("usd"),
            "shipping_mid": calculation_result.get("shipping_total", {}).get("mid", {}).get("usd"),
            "customs": calculation_result.get("customs_total", {}).get("usd"),
            "landed_mid_no_repair": calculation_result.get("landed_total", {}).get("mid", {}).get("usd"),
            "repair_mid": calculation_result.get("repair", {}).get("mid", {}).get("usd"),
            "all_in_mid": calculation_result.get("all_in_total", {}).get("mid", {}).get("usd"),
        },
        "customs_details": {
            "age_years": calculation_result.get("customs", {}).get("vehicle_age_years"),
            "excise_gel": calculation_result.get("customs", {}).get("excise_gel"),
            "import_duty_gel": calculation_result.get("customs", {}).get("import_duty_gel"),
            "clearance_fees_gel": calculation_result.get("customs", {}).get("clearance_fees_total_gel"),
            "is_rhd": calculation_result.get("customs", {}).get("is_right_hand_drive"),
            "is_converted_steering": calculation_result.get("customs", {}).get("is_converted_steering"),
        },
        "market_comparison": {
            "verdict": market_comparison.get("verdict"),
            "market_median_usd": market_comparison.get("market_median_usd"),
            "savings_usd": market_comparison.get("savings_usd"),
            "savings_pct": market_comparison.get("savings_pct"),
        },
        "listing_notes": listing_notes or "",
        "attached_photos": image_count,
    }

    return (
        "შენ ხარ BidCheck-ის ავტომობილის იმპორტის მრჩეველი (აშშ-ის აუქციონები Copart/IAAI → საქართველო, 2026 წლის კანონი №1477). "
        "გააანალიზე მოცემული JSON მონაცემები"
        + (f" და ატვირთული {image_count} ფოტო" if image_count > 0 else "")
        + " და დააბრუნე მხოლოდ ვალიდური JSON ქართულ ენაზე შემდეგი სტრუქტურით:\n"
        '{"risk_level":"low|medium|high","headline":"1 მოკლე მკაფიო დასკვნა",'
        '"pros":["2-3 მოკლე პუნქტი"],"risks":["2-4 მოკლე პუნქტი"],'
        '"checklist":["3 კონკრეტული ნაბიჯი ბიდამდე შესამოწმებლად"],'
        '"photo_notes":"მოკლე წინასწარი შეფასება ფოტოებზე ან null თუ ფოტო არ არის",'
        '"repair_breakdown":{"items":[{"part":"კონკრეტული დეტალი/სამუშაო თბილისში (მაგ. წინა ბამპერი + შეღებვა)","min_usd":250,"max_usd":450,"note":"ხილული ან სავარაუდო"}],'
        '"estimated_total_min_usd":1100,"estimated_total_max_usd":1950,'
        '"hidden_risks":["1-3 შესაძლო დამალული დაზიანება, რაც ფოტოზე/აღწერაში არ ჩანს"]}}\n'
        "repair_breakdown.items-ში ჩამოთვალე 3–6 კონკრეტული დეტალი/სამუშაო თბილისის რეალური ფასებით (USD) მხოლოდ მაშინ, როცა მოწოდებულია ფოტო (attached_photos > 0) ან დაზიანების აღწერა (listing_notes). "
        "სტატუსი „ხილული“ გამოიყენე მხოლოდ მაშინ, როცა რეალური ფოტო ან დაზიანების აღწერა/ველებია მოწოდებული; თუ ფოტოც და აღწერაც ცარიელია, არავითარ შემთხვევაში არ გამოიგონო „ხილული წინა ბამპერი/ფარები“ და დააბრუნე repair_breakdown: null (გააკეთე მხოლოდ მოდელის ზოგადი ფინანსური შეფასება). "
        "თუ ფოტოები ატვირთულია ან listing_notes-ში დაზიანება წერია, repair_breakdown ააგე ზუსტად მაგ დაზიანებაზე (ზოგადი 'მსუბუქი/საშუალო' ფრაზების ნაცვლად). "
        "გაითვალისწინე: 2026 წელს 6 წელზე ძველ მანქანაზე (არა-EV) მოქმედებს 3× აქციზი; "
        "მარჯვენა/გადატანილ საჭეზე 3× (EV-ზე 3,000 ₾); რემონტი ცალკე ბლოკია. "
        "წერე მხოლოდ სუფთა, ბუნებრივი ქართული ავტოტერმინოლოგიით (არანაირი რუსული სიტყვები, კირილიცა ან ხელოვნური კალკები — არ გამოიყენო „გრუში“, „სათაური“ Title-ის ნაცვლად, „გეომეტრიის საბაზისო ჩარჩო“; გამოიყენე „ცხაურა/აბლიცოვკა“, „ტაითლი“, „ლანჟერონი“, „რადიატორის სამაგრი“, „სავალი ნაწილის ბერკეტი“). "
        "მკაცრად აკრძალულია ინგლისური კოდის ტოკენების, snake_case ან JSON გასაღებების ჩასმა პასუხის ტექსტში (მაგ. არ გამოიყენო front_end, rear_end, side_impact, is_operable: true, clean_title, damage_type) — ყველაფერი დაწერე 100% ბუნებრივი, გამართული ქართულით (მაგ. „წინა ნაწილის დაზიანება“, „მანქანა მუშა მდგომარეობაშია“). "
        "თუ ფოტოები ატვირთულია, photo_notes-ში აუცილებლად აღნიშნე, რომ შეფასება წინასწარია.\n"
        f"მონაცემები:\n{json.dumps(summary, ensure_ascii=False)}"
    )


def _normalize_gemini_response(
    raw_text: str,
    has_images: bool,
    fallback_breakdown: dict[str, Any] | None = None,
    has_notes: bool = False,
) -> dict[str, Any]:
    cleaned = raw_text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.IGNORECASE | re.DOTALL).strip()

    parsed = json.loads(cleaned)
    if not isinstance(parsed, dict):
        raise ValueError("Gemini response is not a JSON object.")

    risk_level = str(parsed.get("risk_level") or "").strip().lower()
    if risk_level not in _RISK_LEVELS:
        raise ValueError("Invalid risk_level from Gemini.")

    headline = str(parsed.get("headline") or "").strip()
    pros = [str(x).strip() for x in (parsed.get("pros") or []) if str(x).strip()]
    risks = [str(x).strip() for x in (parsed.get("risks") or []) if str(x).strip()]
    checklist = [str(x).strip() for x in (parsed.get("checklist") or []) if str(x).strip()]
    if not headline or not pros or not risks or not checklist:
        raise ValueError("Incomplete fields in Gemini response.")

    raw_photo = parsed.get("photo_notes")
    photo_notes: str | None = None
    if has_images:
        note = str(raw_photo).strip() if raw_photo else "ატვირთულ ფოტოებზე წინასწარი შეფასება დასრულდა."
        if "წინასწარ" not in note.lower():
            note = f"{note} (შენიშვნა: შეფასება წინასწარია.)"
        photo_notes = note

    allow_visible = bool(has_images or has_notes)
    repair_breakdown = (
        _normalize_repair_breakdown(parsed.get("repair_breakdown"), allow_visible=allow_visible)
        if (allow_visible or fallback_breakdown is not None)
        else None
    ) or fallback_breakdown

    return {
        "source": "gemini",
        "risk_level": risk_level,
        "headline": headline,
        "pros": pros[:3],
        "risks": risks[:4],
        "checklist": checklist[:3],
        "photo_notes": photo_notes,
        "repair_breakdown": repair_breakdown,
    }


def _sanitize_error_text(text: str, api_key: str) -> str:
    cleaned = (text or "").strip().replace("\n", " ")
    if api_key:
        cleaned = cleaned.replace(api_key, "[REDACTED]")
    return cleaned[:240]


def post_gemini_generate_content(
    body: dict[str, Any],
    *,
    api_key: str | None = None,
    model: str | None = None,
    timeout: float = GEMINI_TIMEOUT_SECONDS,
    client: httpx.Client | None = None,
) -> tuple[dict[str, Any], str]:
    """Call Gemini ``generateContent`` with automatic ``AQ.`` Vertex AI endpoint fallback.

    Returns ``(json_payload, endpoint_name)``.
    """
    env_key, env_model = _get_gemini_config()
    resolved_key = (api_key if api_key is not None else env_key).strip()
    resolved_model = (model if model is not None else env_model).strip() or DEFAULT_GEMINI_MODEL
    if not resolved_key:
        raise ValueError("GEMINI_API_KEY is not configured.")

    headers = {
        "Content-Type": "application/json",
        "x-goog-api-key": resolved_key,
    }
    primary_url = GEMINI_API_URL.format(model=resolved_model)
    fallback_url = AIPLATFORM_GEMINI_API_URL.format(model=resolved_model)

    def _send(url: str) -> httpx.Response:
        if client is not None:
            return client.post(url, json=body, headers=headers, timeout=timeout)
        with httpx.Client(timeout=timeout) as http_client:
            return http_client.post(url, json=body, headers=headers)

    response = _send(primary_url)
    endpoint_used = "generativelanguage"

    if resolved_key.startswith("AQ.") and response.status_code in (401, 403):
        logger.warning(
            "Gemini primary endpoint returned %s for AQ. key; retrying aiplatform endpoint (model=%s)",
            response.status_code,
            resolved_model,
        )
        response = _send(fallback_url)
        endpoint_used = "aiplatform"

    response.raise_for_status()
    return response.json(), endpoint_used


def check_gemini_status(
    *,
    client: httpx.Client | None = None,
    timeout: float = 8.0,
) -> dict[str, Any]:
    """Verify whether GEMINI_API_KEY is loaded and accepted by the Gemini API."""
    api_key, model = _get_gemini_config()
    if not api_key:
        return {
            "key_loaded": False,
            "model": model,
            "live_ok": False,
            "endpoint": None,
            "status_code": None,
            "error_message": "GEMINI_API_KEY არ არის მითითებული .env ფაილში.",
        }

    ping_body = {
        "contents": [{"parts": [{"text": "Reply OK"}]}],
        "generationConfig": {"maxOutputTokens": 4},
    }
    try:
        _, endpoint = post_gemini_generate_content(
            ping_body,
            api_key=api_key,
            model=model,
            timeout=timeout,
            client=client,
        )
        return {
            "key_loaded": True,
            "model": model,
            "live_ok": True,
            "endpoint": endpoint,
            "status_code": 200,
            "error_message": None,
        }
    except httpx.HTTPStatusError as exc:
        err_msg = exc.response.reason_phrase or "HTTP error"
        try:
            err_json = exc.response.json()
            if isinstance(err_json, dict) and isinstance(err_json.get("error"), dict):
                err_msg = str(err_json["error"].get("message") or err_msg)
        except ValueError:
            pass
        return {
            "key_loaded": True,
            "model": model,
            "live_ok": False,
            "endpoint": None,
            "status_code": exc.response.status_code,
            "error_message": _sanitize_error_text(err_msg, api_key),
        }
    except httpx.TimeoutException:
        return {
            "key_loaded": True,
            "model": model,
            "live_ok": False,
            "endpoint": None,
            "status_code": None,
            "error_message": f"Gemini API timeout ({timeout:.0f}s).",
        }
    except httpx.HTTPError as exc:
        return {
            "key_loaded": True,
            "model": model,
            "live_ok": False,
            "endpoint": None,
            "status_code": None,
            "error_message": _sanitize_error_text(type(exc).__name__, api_key),
        }


def _call_gemini_api(
    *,
    api_key: str,
    model: str,
    prompt: str,
    normalized_images: list[dict[str, str]],
    fallback_breakdown: dict[str, Any] | None = None,
    has_notes: bool = False,
    client: httpx.Client | None = None,
    timeout: float = GEMINI_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    parts: list[dict[str, Any]] = [{"text": prompt}]
    for img in normalized_images:
        parts.append(
            {
                "inline_data": {
                    "mime_type": img["mime_type"],
                    "data": img["data"],
                }
            }
        )

    body = {
        "contents": [{"parts": parts}],
        "generationConfig": {
            "responseMimeType": "application/json",
            "temperature": 0.3,
        },
    }
    payload, _ = post_gemini_generate_content(
        body,
        api_key=api_key,
        model=model,
        timeout=timeout,
        client=client,
    )
    raw_text = payload["candidates"][0]["content"]["parts"][0]["text"]
    return _normalize_gemini_response(
        raw_text,
        has_images=bool(normalized_images),
        fallback_breakdown=fallback_breakdown,
        has_notes=has_notes,
    )


def analyze_deal(
    car_data: dict[str, Any],
    calculation_result: dict[str, Any],
    market_comparison: dict[str, Any],
    listing_notes: str = "",
    images: list[dict[str, Any]] | None = None,
    *,
    client: httpx.Client | None = None,
    timeout: float = GEMINI_TIMEOUT_SECONDS,
    now: float | None = None,
) -> dict[str, Any]:
    """Analyze a vehicle import deal using Gemini AI or a smart rule-based fallback.

    Caches photo-less responses in memory for 1 hour to conserve AI quota.
    """
    normalized_images = normalize_images(images)
    api_key, model = _get_gemini_config()
    current_time = time.time() if now is None else now
    use_cache = not normalized_images
    cache_key = (
        _build_ai_cache_key(car_data, calculation_result, listing_notes, bool(api_key))
        if use_cache
        else None
    )

    if use_cache and cache_key is not None:
        with _ai_cache_lock:
            cached = _ai_cache.get(cache_key)
            if cached is not None:
                cached_at, cached_payload = cached
                if (current_time - cached_at) < AI_CACHE_TTL_SECONDS:
                    return copy.deepcopy(cached_payload)
                _ai_cache.pop(cache_key, None)

    if api_key:
        prompt = _build_gemini_prompt(
            car_data=car_data,
            calculation_result=calculation_result,
            market_comparison=market_comparison,
            listing_notes=listing_notes,
            image_count=len(normalized_images),
        )
        try:
            fallback_bd = _build_rule_based_repair_breakdown(
                car_data,
                calculation_result,
                listing_notes,
                has_images=bool(normalized_images),
            )
            result = _call_gemini_api(
                api_key=api_key,
                model=model,
                prompt=prompt,
                normalized_images=normalized_images,
                fallback_breakdown=fallback_bd,
                has_notes=bool(str(listing_notes or "").strip()),
                client=client,
                timeout=timeout,
            )
            if use_cache and cache_key is not None:
                with _ai_cache_lock:
                    _ai_cache[cache_key] = (current_time, copy.deepcopy(result))
            return result
        except httpx.HTTPStatusError as exc:
            reason = (exc.response.reason_phrase or "").strip()
            logger.warning(
                "Gemini API HTTP error: status=%s reason=%s model=%s",
                exc.response.status_code,
                reason or "unknown",
                model,
            )
        except httpx.TimeoutException:
            logger.warning("Gemini API timeout after %.1fs (model=%s)", timeout, model)
        except httpx.HTTPError as exc:
            logger.warning(
                "Gemini API connection error: %s (model=%s)",
                type(exc).__name__,
                model,
            )
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            logger.warning(
                "Gemini API invalid response: %s (model=%s)",
                type(exc).__name__,
                model,
            )

    result = _build_rule_based_analysis(
        car_data=car_data,
        calculation_result=calculation_result,
        market_comparison=market_comparison,
        listing_notes=listing_notes,
        normalized_images=normalized_images,
    )
    # Cache deterministic rule-based results only when no API key is configured
    # (never pin a transient Gemini failure fallback for 1 hour).
    if use_cache and cache_key is not None and not api_key:
        with _ai_cache_lock:
            _ai_cache[cache_key] = (current_time, copy.deepcopy(result))
    return result
