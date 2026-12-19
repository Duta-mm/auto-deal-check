# AUTO DEAL CHECK

> Buy smarter. Import smarter.

ამერიკული აუქციონებიდან (**Copart / IAAI**) საქართველოში ავტომობილის ჩამოყვანის სრული ხარჯების კალკულატორი, ქართულ ბაზართან შედარების პლატფორმა და AI ასისტენტი.

## ტექნოლოგიური სტეკი

- **მიმდინარე Backend:** Python + FastAPI + httpx + Pydantic
- **მიმდინარე Frontend:** ერთფაილიანი `frontend/index.html` (CSS + vanilla JS, მობილურზე ადაპტირებული)
- **CI:** GitHub Actions (`.github/workflows/ci.yml` — Python 3.12 + `pytest -v`)
- **მომავალი ეტაპი (Roadmap):** Next.js + TypeScript frontend, PostgreSQL ბაზა, Docker / Linux VPS / Nginx

## განვითარების ეტაპები (Roadmap)

1. **MVP ხელით შეყვანის კალკულატორი** — აუქციონის საკომისიოები (`buyer_profile`, `bid_mode`), გადაზიდვა, 2026 წლის განბაჟება (კანონი №1477 + 480 ₾ RS.ge), ჯამური ხარჯი USD/GEL-ში, `max-bid` რეჟიმი.
2. **ქართული ბაზრის შედარება** — 67 მოდელის კატალოგი + ცოცხალი ძებნა (Copart / MyAuto / Autospot / Autopapa).
3. **ლინკის / VIN-ის ამოცნობა** — 3-შრიანი ამოცნობა SSRF დაცვით.
4. **AI ასისტენტი** — რისკების ანალიზი, ფოტოების წინასწარი შეფასება და სასაუბრო ავტო-შემრჩევი.
5. **Pro პლატფორმა** — Next.js + PostgreSQL, ანგარიშები, ისტორია, მონიტორინგი და ანალიტიკა.

## პროექტის ძირითადი წესები

- **რემონტის ხარჯი ყოველთვის ცალკე ჩანს** — `repair` არასოდეს არ იკარგება ჩამოყვანის საბაზისო ღირებულებაში (`landed_total`); `all_in_total` ყოველთვის ცალკე ბრუნდება.
- **სავალდებულო დიაპაზონი (Low / Mid / High)** — შედეგში ყოველთვის არის `low`, `mid` და `high` შეფასება.
- **მონაცემების სანდოობა (`data_sources`)** — თითოეული კომპონენტი აღნიშნულია წყაროთი და სანდოობის დონით (`official` / `live` / `estimated`).
- **კონფიგურირებადი ტარიფები** — საკომისიოები, გადაზიდვა, განბაჟება და FX კურსი ინახება ტიპირებულ `dataclass` კონფიგურაციებში.
- **უსაფრთხოება** — SSRF allowlist `decoder.py`-ში (`copart.com`, `www.copart.com`, `iaai.com`, `www.iaai.com`) და IP sliding-window rate limiting AI/search ენდფოინთებზე (`20 req/min`).
- **ტესტები** — ყველა ცვლილება იფარება `pytest` ტესტებით (`tests/`).

## რეპოზიტორიის სტრუქტურა

```text
auto-deal-check/
├── .github/workflows/ci.yml
├── backend/
│   ├── ai/             # AI მრჩეველი და Gemini დიაგნოსტიკა
│   ├── auctions/       # Copart / IAAI პროფილები + 3-შრიანი decoder (SSRF დაცვით)
│   ├── calculators/    # მთავარი კალკულატორი + რეალისტური რემონტის მოდული
│   ├── customs/        # საქართველოს 2026 განბაჟება (კანონი №1477)
│   ├── market/         # FX, კატალოგი (67 მოდელი), შედარება, recommender, live_search
│   ├── shipping/       # აშშ შიდა და საზღვაო ტარიფები
│   └── main.py         # FastAPI აპლიკაცია + Rate Limiter
├── frontend/index.html # სრული ქართულენოვანი ვებინტერფეისი
├── database/           # PostgreSQL მიგრაციები (მომავალი ეტაპი)
├── docs/               # დოკუმენტაცია
└── tests/              # pytest ტესტები
```

## ტესტების გაშვება

```powershell
.\.venv\Scripts\pytest.exe -v
```
