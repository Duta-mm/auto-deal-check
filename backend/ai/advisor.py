"""AI Deal Advisor combining Gemini multimodal analysis with rule-based fallback."""

from __future__ import annotations

import json
import logging
import os
import re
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

_RISK_LEVELS = frozenset({"low", "medium", "high"})
_DATA_URL_RE = re.compile(r"^data:([^;]+);base64,(.+)$", re.DOTALL | re.IGNORECASE)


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

    return {
        "source": "rule_based",
        "risk_level": risk_level,
        "headline": headline,
        "pros": pros,
        "risks": risks,
        "checklist": checklist,
        "photo_notes": photo_notes,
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
        "შენ ხარ AUTO DEAL CHECK-ის ავტომობილის იმპორტის მრჩეველი (აშშ-ის აუქციონები Copart/IAAI → საქართველო, 2026 წლის კანონი №1477). "
        "გააანალიზე მოცემული JSON მონაცემები"
        + (f" და ატვირთული {image_count} ფოტო" if image_count > 0 else "")
        + " და დააბრუნე მხოლოდ ვალიდური JSON ქართულ ენაზე შემდეგი სტრუქტურით:\n"
        '{"risk_level":"low|medium|high","headline":"1 მოკლე მკაფიო დასკვნა",'
        '"pros":["2-3 მოკლე პუნქტი"],"risks":["2-4 მოკლე პუნქტი"],'
        '"checklist":["3 კონკრეტული ნაბიჯი ბიდამდე შესამოწმებლად"],'
        '"photo_notes":"მოკლე წინასწარი შეფასება ფოტოებზე ან null თუ ფოტო არ არის"}\n'
        "გაითვალისწინე: 2026 წელს 6 წელზე ძველ მანქანაზე (არა-EV) მოქმედებს 3× აქციზი; "
        "მარჯვენა/გადატანილ საჭეზე 3× (EV-ზე 3,000 ₾); რემონტი ცალკე ბლოკია. "
        "თუ ფოტოები ატვირთულია, photo_notes-ში აუცილებლად აღნიშნე, რომ შეფასება წინასწარია.\n"
        f"მონაცემები:\n{json.dumps(summary, ensure_ascii=False)}"
    )


def _normalize_gemini_response(raw_text: str, has_images: bool) -> dict[str, Any]:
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

    return {
        "source": "gemini",
        "risk_level": risk_level,
        "headline": headline,
        "pros": pros[:3],
        "risks": risks[:4],
        "checklist": checklist[:3],
        "photo_notes": photo_notes,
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
    return _normalize_gemini_response(raw_text, has_images=bool(normalized_images))


def analyze_deal(
    car_data: dict[str, Any],
    calculation_result: dict[str, Any],
    market_comparison: dict[str, Any],
    listing_notes: str = "",
    images: list[dict[str, Any]] | None = None,
    *,
    client: httpx.Client | None = None,
    timeout: float = GEMINI_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """Analyze a vehicle import deal using Gemini AI or a smart rule-based fallback."""
    normalized_images = normalize_images(images)
    api_key, model = _get_gemini_config()

    if api_key:
        prompt = _build_gemini_prompt(
            car_data=car_data,
            calculation_result=calculation_result,
            market_comparison=market_comparison,
            listing_notes=listing_notes,
            image_count=len(normalized_images),
        )
        try:
            return _call_gemini_api(
                api_key=api_key,
                model=model,
                prompt=prompt,
                normalized_images=normalized_images,
                client=client,
                timeout=timeout,
            )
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

    return _build_rule_based_analysis(
        car_data=car_data,
        calculation_result=calculation_result,
        market_comparison=market_comparison,
        listing_notes=listing_notes,
        normalized_images=normalized_images,
    )
