# AUTO DEAL CHECK

> Buy smarter. Import smarter.

ამერიკული აუქციონებიდან (**Copart / IAAI**) საქართველოში ავტომობილის ჩამოყვანის სრული ხარჯების კალკულატორი, ქართულ ბაზართან შედარების სისტემა და AI ავტო-მრჩეველი.

## ძირითადი შესაძლებლობები

- **2026 წლის ოფიციალური ტარიფები:**
  - საქართველოს განბაჟება (**კანონი №1477**, ძალაშია `02.04.2026`-დან) + **RS.ge `480 ₾`** ფიქსირებული გაფორმება.
  - **Copart** (`standard_secured` / `standard_unsecured`) და **IAAI** (`standard_volume` / `high_volume`) საკომისიოები + `Live` / `Pre-bid` რეჟიმები.
  - ცოცხალი **NBG USD/GEL** კურსი 6-საათიანი ქეშით (`GET /api/fx/refresh`).
- **რეალისტური რემონტი (ცალკე ბლოკად):** თბილისის ბრენდ-კოეფიციენტები (`mass_market`, `ev`, `premium`, `luxury`), დაზიანების ტიპები, აირბაგები და `inoperable` დანამატები.
- **🎯 მაქსიმალური ბიდის რეჟიმი:** binary search უკუთვლით ითვლის ზუსტ მაქსიმალურ ბიდს აუქციონზე სრული ბიუჯეტიდან.
- **3-შრიანი VIN / ლინკის ამოცნობა:** Copart საჯარო lot endpoint → NHTSA vPIC VIN API → მოდელის კატალოგი და დაზიანების mapping (SSRF დაცვით).
- **ქართული ბაზრის შედარება:** **67** პოპულარული მოდელის კატალოგი + ცოცხალი ძებნა **Copart / MyAuto / Autospot / Autopapa**-ზე.
- **🤖 AI მრჩეველი და ავტო-შემრჩევი:** რისკების შეფასება, ფოტოების წინასწარი ანალიზი (1–3 ფოტო) და ბიუჯეტზე მორგებული რეკომენდაციები ქართული ჟარგონის მხარდაჭერით.
- **UX და სანდოობა:** გაზიარებადი ლინკები, `localStorage` ისტორია (ბოლო 8 გამოთვლა), `$ USD | ₾ GEL` გადამრთველი და `data_sources` სანდოობის ზოლი.

## მიმდინარე ტექნოლოგიური სტეკი

- **Backend:** Python 3.12+ / FastAPI / httpx / Pydantic
- **Frontend:** ერთფაილიანი `frontend/index.html` (responsive CSS + vanilla JS)
- **CI:** GitHub Actions (`.github/workflows/ci.yml`)
- **დაგეგმილი მომავალ ეტაპზე:** Next.js + TypeScript frontend, PostgreSQL ბაზა, Docker / Nginx deploy

## ლოკალური გაშვება

```powershell
# 1. ვირტუალური გარემოს გააქტიურება და პაკეტების დაყენება
.\.venv\Scripts\pip.exe install -r requirements.txt

# 2. (არასავალდებულო) AI რეჟიმის კონფიგურაცია
Copy-Item .env.example .env
# ჩაწერეთ GEMINI_API_KEY .env ფაილში

# 3. სერვერის გაშვება
.\.venv\Scripts\uvicorn.exe backend.main:app --reload
```

ბრაუზერში გახსენით `http://127.0.0.1:8000` (Swagger docs: `http://127.0.0.1:8000/docs`).

## ტესტების გაშვება

```powershell
.\.venv\Scripts\pytest.exe -v
```

## მთავარი API ენდფოინთები

| მეთოდი | გზა | აღწერა |
|---|---|---|
| `GET` | `/api/health` | სერვისის სტატუსი |
| `GET` | `/api/options` | შტატები, აუქციონები, პროფილები, `bid_mode`, ცოცხალი NBG კურსი |
| `GET` | `/api/fx/refresh` | NBG კურსის ქეშის განახლება |
| `GET` | `/api/presets` | პოპულარული მოდელების 1-კლიკიანი პრესეტები |
| `GET` | `/api/ai/status` | AI კონფიგურაციისა და კავშირის დიაგნოსტიკა |
| `POST` | `/api/calculate` | სრული ხარჯთაღრიცხვა, რემონტი, ბაზრის შედარება, `data_sources` |
| `POST` | `/api/max-bid` | მაქსიმალური ბიდის უკუთვლა სრული ბიუჯეტიდან |
| `POST` | `/api/smart-fill` | VIN / Copart / IAAI ბმულის 3-შრიანი ამოცნობა |
| `POST` | `/api/ai-review` | AI რისკების ანალიზი (+ 1–3 ფოტო, rate limited) |
| `POST` | `/api/recommend` | AI ავტო-შემრჩევი ბიუჯეტით (rate limited) |
| `POST` | `/api/market/live-listings` | ცოცხალი Copart / MyAuto ლინკების ძებნა (rate limited) |
