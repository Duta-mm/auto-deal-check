"""Smart Georgian/Latin/mixed vehicle search with synonyms and fuzzy matching."""

from __future__ import annotations

import difflib
import re
from typing import Any

from backend.market.comparison import load_market_catalog

_KA_TO_LAT: dict[str, str] = {
    "ა": "a",
    "ბ": "b",
    "გ": "g",
    "დ": "d",
    "ე": "e",
    "ვ": "v",
    "ზ": "z",
    "თ": "t",
    "ი": "i",
    "კ": "k",
    "ლ": "l",
    "მ": "m",
    "ნ": "n",
    "ო": "o",
    "პ": "p",
    "ჟ": "zh",
    "რ": "r",
    "ს": "s",
    "ტ": "t",
    "უ": "u",
    "ფ": "p",
    "ქ": "k",
    "ღ": "gh",
    "ყ": "k",
    "შ": "sh",
    "ჩ": "ch",
    "ც": "ts",
    "ძ": "dz",
    "წ": "ts",
    "ჭ": "ch",
    "ხ": "kh",
    "ჯ": "j",
    "ჰ": "h",
}

# Exact phrase/token synonyms (Georgian + common Latin typos -> canonical English)
_PHRASE_SYNONYMS: list[tuple[str, str]] = [
    ("ლენდ როვერი", "land rover"),
    ("ლენდ როვერ", "land rover"),
    ("რეინჯ როვერი", "range rover"),
    ("რეინჯ როვერ", "range rover"),
    ("რეინჯი", "range rover"),
    ("რეინჯ", "range rover"),
    ("მერსედეს ბენცი", "mercedes-benz"),
    ("მერსედეს ბენც", "mercedes-benz"),
    ("გრანდ ჩეროკი", "grand cherokee"),
    ("კოროლა კროსი", "corolla cross"),
    ("კოროლა კროს", "corolla cross"),
    ("იქს 1", "x1"),
    ("იქს 3", "x3"),
    ("იქს 5", "x5"),
    ("იქს 6", "x6"),
    ("იქს1", "x1"),
    ("იქს3", "x3"),
    ("იქს5", "x5"),
    ("იქს6", "x6"),
    ("რავ 4", "rav4"),
    ("რავ4", "rav4"),
    ("სიარვი", "cr-v"),
    ("ცრვ", "cr-v"),
    ("ჰრვ", "hr-v"),
    ("მოდელ 3", "model 3"),
    ("მოდელ y", "model y"),
    ("მოდელ s", "model s"),
    ("მოდელ x", "model x"),
    ("მოდელი 3", "model 3"),
    ("მოდელი y", "model y"),
    ("მოდელი s", "model s"),
    ("მოდელი x", "model x"),
    ("ფ 150", "f-150"),
    ("ფ150", "f-150"),
]

_WORD_SYNONYMS: dict[str, str] = {
    # Makes
    "პორშე": "porsche",
    "პორშ": "porsche",
    "porshe": "porsche",
    "porsh": "porsche",
    "porche": "porsche",
    "ბეემვე": "bmw",
    "ბმვ": "bmw",
    "ბემვე": "bmw",
    "beemve": "bmw",
    "მერსედესი": "mercedes-benz",
    "მერსედეს": "mercedes-benz",
    "მერსი": "mercedes-benz",
    "მერს": "mercedes-benz",
    "mersedes": "mercedes-benz",
    "mersi": "mercedes-benz",
    "mercedes": "mercedes-benz",
    "mb": "mercedes-benz",
    "აუდი": "audi",
    "აუდ": "audi",
    "ლექსუსი": "lexus",
    "ლექსუს": "lexus",
    "ლექსო": "lexus",
    "leksus": "lexus",
    "ტოიოტა": "toyota",
    "ტოიოტ": "toyota",
    "toiota": "toyota",
    "ჰონდა": "honda",
    "ჰონდ": "honda",
    "ჰიუნდაი": "hyundai",
    "ჰიუნდა": "hyundai",
    "hundai": "hyundai",
    "კია": "kia",
    "ფორდი": "ford",
    "ფორდ": "ford",
    "შევროლე": "chevrolet",
    "შევროლეტ": "chevrolet",
    "შევროლ": "chevrolet",
    "chevy": "chevrolet",
    "მაზდა": "mazda",
    "სუბარუ": "subaru",
    "ნისანი": "nissan",
    "ნისან": "nissan",
    "ფოლკსვაგენი": "volkswagen",
    "ფოლკსვაგენ": "volkswagen",
    "ვოლკსვაგენი": "volkswagen",
    "ვვ": "volkswagen",
    "vw": "volkswagen",
    "ჯიპი": "jeep",
    "ჯიპ": "jeep",
    "ტესლა": "tesla",
    "ტესლ": "tesla",
    "დოჯი": "dodge",
    "დოჯ": "dodge",
    "ვოლვო": "volvo",
    "მიცუბიში": "mitsubishi",
    "მიცუბიშ": "mitsubishi",
    "აკურა": "acura",
    "ინფინიტი": "infiniti",
    "ინფინიტ": "infiniti",
    "ჯიემსი": "gmc",
    "მინი": "mini",
    # Models
    "ქემრი": "camry",
    "ქამრი": "camry",
    "კამრი": "camry",
    "კემრი": "camry",
    "kemri": "camry",
    "kamri": "camry",
    "პრიუსი": "prius",
    "პრიუს": "prius",
    "კოროლა": "corolla",
    "კოროლ": "corolla",
    "ჰაილენდერი": "highlander",
    "ჰაილენდერ": "highlander",
    "სიენა": "sienna",
    "ტაკომა": "tacoma",
    "ტუნდრა": "tundra",
    "ვენზა": "venza",
    "ავალონი": "avalon",
    "ავალონ": "avalon",
    "სივიკი": "civic",
    "სივიკ": "civic",
    "აკორდი": "accord",
    "აკორდ": "accord",
    "პილოტი": "pilot",
    "პილოტ": "pilot",
    "ოდისეი": "odyssey",
    "ელანტრა": "elantra",
    "სონატა": "sonata",
    "ტუსონი": "tucson",
    "ტუსონ": "tucson",
    "ტუკსონი": "tucson",
    "ტუკსონ": "tucson",
    "კონა": "kona",
    "პალისადი": "palisade",
    "პალისად": "palisade",
    "ფორტე": "forte",
    "სპორტიჯი": "sportage",
    "სპორტეჯი": "sportage",
    "სორენტო": "sorento",
    "ოპტიმა": "optima",
    "სოული": "soul",
    "ტელურაიდი": "telluride",
    "ტელურაიდ": "telluride",
    "ნირო": "niro",
    "კროსტრეკი": "crosstrek",
    "ფორესტერი": "forester",
    "აუტბექი": "outback",
    "იმპრეზა": "impreza",
    "ლეგასი": "legacy",
    "ფიუჟენი": "fusion",
    "ფიუჟენ": "fusion",
    "ფუჟენი": "fusion",
    "ფუჟენ": "fusion",
    "ესკეიპი": "escape",
    "მუსტანგი": "mustang",
    "მუსტანგ": "mustang",
    "ექსპლორერი": "explorer",
    "ეჯი": "edge",
    "ბრონკო": "bronco",
    "მალიბუ": "malibu",
    "კრუზი": "cruze",
    "ეკვინოქსი": "equinox",
    "როგი": "rogue",
    "ალტიმა": "altima",
    "სენტრა": "sentra",
    "ვრანგლერი": "wrangler",
    "ჯეტა": "jetta",
    "პასატი": "passat",
    "ტიგუანი": "tiguan",
    "კაიენი": "cayenne",
    "კაიენ": "cayenne",
    "kaieni": "cayenne",
    "kayen": "cayenne",
    "მაკანი": "macan",
    "მაკან": "macan",
    "makan": "macan",
    "პანამერა": "panamera",
    "ტაიკანი": "taycan",
    "ტაიკან": "taycan",
    "ჩარჯერი": "charger",
    "ჩელენჯერი": "challenger",
    "დურანგო": "durango",
    "აუტლენდერი": "outlander",
    "კუპერი": "cooper",
    "კუპერ": "cooper",
    "იქს": "x",
}

_YEAR_RE = re.compile(r"\b(199\d|20[0-2]\d)\b")


def transliterate_ka(text: str) -> str:
    return "".join(_KA_TO_LAT.get(ch, ch) for ch in text)


def normalize_search_text(text: str) -> str:
    """Normalize Georgian/Latin/mixed input into canonical lowercase English tokens."""
    low = re.sub(r"\s+", " ", (text or "").strip().lower())
    if not low:
        return ""
    for src, dst in _PHRASE_SYNONYMS:
        low = low.replace(src, dst)
    tokens = re.findall(r"[\w\-]+", low, flags=re.UNICODE)
    out: list[str] = []
    for tok in tokens:
        if tok in _WORD_SYNONYMS:
            out.append(_WORD_SYNONYMS[tok])
            continue
        # Strip trailing Georgian nominative 'ი' if stem matches a synonym
        if tok.endswith("ი") and len(tok) > 3 and tok[:-1] in _WORD_SYNONYMS:
            out.append(_WORD_SYNONYMS[tok[:-1]])
            continue
        out.append(transliterate_ka(tok))
    joined = " ".join(out)
    # Re-apply "x 5" -> "x5" and "f 150" -> "f-150"
    joined = re.sub(r"\bx\s+(\d)\b", r"x\1", joined)
    joined = re.sub(r"\brav\s+4\b", "rav4", joined)
    joined = re.sub(r"\bf\s+150\b", "f-150", joined)
    return re.sub(r"\s+", " ", joined).strip()


def _compact(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", (s or "").lower())


def _split_make_model_no_dup(raw: str) -> tuple[str, str]:
    """Ensure single-word input never duplicates into 'Porsche Porsche'."""
    parts = [p for p in re.split(r"\s+", raw.strip()) if p]
    if not parts:
        return "", ""
    if len(parts) == 1:
        return parts[0], ""
    mk, mdl = parts[0], " ".join(parts[1:])
    if _compact(mk) == _compact(mdl):
        return mk, ""
    return mk, mdl


def resolve_vehicle_query(query: str, catalog: tuple[dict[str, Any], ...] | None = None) -> dict[str, Any] | None:
    """Resolve Georgian/Latin/mixed free-text car query against the catalog.

    Returns dict with:
      - kind: "model" | "brand"
      - year: int | None
      - make: str
      - model: str (empty string when kind == "brand")
      - entry: dict | None
    Or None when input does not resemble any known make or model.
    """
    raw = (query or "").strip()
    if not raw:
        return None
    if re.search(r"https?://", raw, re.IGNORECASE):
        return None

    year_match = _YEAR_RE.search(raw)
    year = int(year_match.group(1)) if year_match else None
    stripped = _YEAR_RE.sub(" ", raw).strip()
    norm = normalize_search_text(stripped)
    if not norm:
        return None
    norm_compact = _compact(norm)

    items = catalog if catalog is not None else load_market_catalog()

    # Collect known makes for brand-only detection
    makes_map: dict[str, str] = {}
    for entry in items:
        mk = entry["make"]
        makes_map[_compact(mk)] = mk
        if mk == "Mercedes-Benz":
            makes_map["mercedes"] = mk
            makes_map["mercedesbenz"] = mk
        elif mk == "Volkswagen":
            makes_map["vw"] = mk
        elif mk == "Land Rover":
            makes_map["rangerover"] = mk

    # 0. Exact brand-only match MUST win before fuzzy model matching (e.g. "mercedes" -> brand)
    if norm_compact in makes_map:
        return {
            "kind": "brand",
            "year": year,
            "make": makes_map[norm_compact],
            "model": "",
            "entry": None,
        }

    # 1. Exact / prefix / alias match on models (best score wins)
    best_entry: dict[str, Any] | None = None
    best_score = 0.0
    for entry in items:
        mk = entry["make"]
        mdl = entry["model"]
        c_mk = _compact(mk)
        c_mdl = _compact(mdl)
        c_full = c_mk + c_mdl
        cands = [_compact(c) for c in [mdl, *entry.get("aliases", [])] if _compact(c)]

        if norm_compact == c_full:
            score = 1000.0 + len(c_full)
        elif norm_compact == c_mdl or norm_compact in cands:
            score = 900.0 + len(norm_compact)
        elif c_mk == "mercedesbenz" and norm_compact == "mercedes" + c_mdl:
            score = 980.0 + len(c_mdl)
        elif c_mk in norm_compact and c_mdl in norm_compact:
            score = 800.0 + len(c_mdl)
        else:
            # Fuzzy fallback on compact full/model string
            sim_full = difflib.SequenceMatcher(None, norm_compact, c_full).ratio()
            sim_mdl = difflib.SequenceMatcher(None, norm_compact, c_mdl).ratio()
            # Also handle "porsche cayen" vs "porsche cayenne"
            if len(norm_compact) >= 4 and (sim_full >= 0.84 or sim_mdl >= 0.82):
                score = 500.0 + max(sim_full, sim_mdl) * 100.0
            else:
                score = 0.0

        # Avoid confusing "corolla cross" with "corolla"
        if "cross" in norm and "cross" not in mdl.lower():
            score = 0.0

        if score > best_score:
            best_score = score
            best_entry = entry

    if best_entry is not None and best_score >= 580.0:
        return {
            "kind": "model",
            "year": year,
            "make": best_entry["make"],
            "model": best_entry["model"],
            "entry": best_entry,
        }

    # 2. Brand-only match (exact or fuzzy)
    if norm_compact in makes_map:
        return {
            "kind": "brand",
            "year": year,
            "make": makes_map[norm_compact],
            "model": "",
            "entry": None,
        }
    if len(norm_compact) >= 4:
        close_makes = difflib.get_close_matches(norm_compact, list(makes_map.keys()), n=1, cutoff=0.80)
        if close_makes:
            return {
                "kind": "brand",
                "year": year,
                "make": makes_map[close_makes[0]],
                "model": "",
                "entry": None,
            }

    return None
