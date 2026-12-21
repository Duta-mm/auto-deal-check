"""Practical Georgian mechanical reliability notes for popular US-to-Georgia imports."""

from __future__ import annotations

from typing import Any

# Normalized lowercase (make, model_substring) -> reliability profile
_MODEL_PROFILES: list[tuple[str, str, dict[str, Any]]] = [
    (
        "toyota",
        "prius",
        {
            "reliability_score": "მაღალი",
            "parts_availability_ge": "ძალიან კარგი",
            "known_issues": [
                "ჰიბრიდის მაღალი ვოლტაჟის ბატარეის უჯრედები და გაგრილების ვენტილატორი.",
                "ინვერტორისა და EGR სისტემის გაჭედვა მაღალ გარბენზე.",
                "ABS ბლოკის (ბუსტერის) ცვეთა 200+ ათ. კმ-ზე.",
            ],
            "pre_buy_check": "გადაამოწმე ჰიბრიდის ბატარეის ბალანსი და წყლის/დატბორვის ნიშნები საბარგულში.",
        },
    ),
    (
        "toyota",
        "camry",
        {
            "reliability_score": "მაღალი",
            "parts_availability_ge": "ძალიან კარგი",
            "known_issues": [
                "2.5L ძრავზე ზოგჯერ წყლის ტუმბოს ჟონვა და ადრეული მოდელების ზეთის მოხმარება.",
                "ჰიბრიდ ვერსიაზე ბატარეის ფილტრის გაჭედვა.",
            ],
            "pre_buy_check": "შეამოწმე წინა ლონჟერონი და უკანა კრილოს შეკეთების ხარისხი — ხშირია ტაქსის გარბენი.",
        },
    ),
    (
        "toyota",
        "corolla",
        {
            "reliability_score": "მაღალი",
            "parts_availability_ge": "ძალიან კარგი",
            "known_issues": [
                "CVT გადაცემათა კოლოფში ზეთის დაგვიანებული შეცვლა ამცირებს რესურსს.",
                "სალონის მცირე ხმაური და თხელი ლაქ-საღებავი.",
            ],
            "pre_buy_check": "გადაამოწმე Carfax-ში გარბენი და CVT ზეთის სერვისის ისტორია.",
        },
    ),
    (
        "toyota",
        "rav4",
        {
            "reliability_score": "მაღალი",
            "parts_availability_ge": "ძალიან კარგი",
            "known_issues": [
                "2019–2021 წლებში ავტომატური კოლოფის პროგრამული ბიძგები.",
                "ჰიბრიდზე უკანა მაღალი ვოლტაჟის კაბელის (Cablegate) კოროზია ჩრდილოეთ შტატებიდან.",
            ],
            "pre_buy_check": "თუ ჩრდილოეთის შტატიდანაა (NY, NJ, IL), აუცილებლად შეამოწმე ძირი კოროზიაზე.",
        },
    ),
    (
        "toyota",
        "highlander",
        {
            "reliability_score": "მაღალი",
            "parts_availability_ge": "კარგი",
            "known_issues": [
                "8-სიჩქარიან ავტომატიკაზე (2017–2020) შესაძლო ხმაური და გადართვის ბიძგები.",
                "3.5L V6 ძრავზე წინა ხუფის ზეთის ჟონვა მაღალ გარბენზე.",
            ],
            "pre_buy_check": "დარწმუნდი, რომ კოლოფი ცივზე და ცხელზე რბილად რთავს სიჩქარეებს.",
        },
    ),
    (
        "toyota",
        "4runner",
        {
            "reliability_score": "მაღალი",
            "parts_availability_ge": "კარგი",
            "known_issues": [
                "ჩარჩოს (რამის) ჟანგი მარილიანი გზების მქონე შტატებიდან.",
                "მაღალი საწვავის ხარჯი 4.0L V6 ძრავზე.",
            ],
            "pre_buy_check": "ფოტოებზე და ვიდეოზე აუცილებლად მოითხოვე ჩარჩოსა და ძირის დათვალიერება.",
        },
    ),
    (
        "toyota",
        "tacoma",
        {
            "reliability_score": "მაღალი",
            "parts_availability_ge": "კარგი",
            "known_issues": [
                "ჩარჩოს კოროზიის რისკი ზამთრიან შტატებში.",
                "3.5L ძრავზე წყლის ტუმბო და ავტომატიკის ნელი გადართვა.",
            ],
            "pre_buy_check": "შეამოწმე ძარის გეომეტრია და ძირი კოროზიაზე.",
        },
    ),
    (
        "lexus",
        "rx",
        {
            "reliability_score": "მაღალი",
            "parts_availability_ge": "კარგი",
            "known_issues": [
                "წინა ამორტიზატორები და სავალი ნაწილი შედარებით ძვირია.",
                "3.5L ძრავზე წყლის ტუმბოსა და ზეთის მილების ჟონვა.",
            ],
            "pre_buy_check": "გადაამოწმე სერვისის ისტორია და ჰიბრიდ ვერსიაზე ბატარეის გაგრილება.",
        },
    ),
    (
        "lexus",
        "es",
        {
            "reliability_score": "მაღალი",
            "parts_availability_ge": "კარგი",
            "known_issues": [
                "ორიგინალი ფარებისა და კუზაოს ნაწილების მაღალი ფასი.",
                "სალონის ტყავისა და მულტიმედიის ცვეთა მაღალ გარბენზე.",
            ],
            "pre_buy_check": "ფრონტალური დაზიანებისას წინასწარ გადაამოწმე LED ფარების ფასი თბილისში.",
        },
    ),
    (
        "lexus",
        "nx",
        {
            "reliability_score": "მაღალი",
            "parts_availability_ge": "კარგი",
            "known_issues": [
                "2.0T ტურბო ძრავზე აუცილებელია ხარისხიანი ზეთი და დროული შეცვლა.",
                "წინა ბამპერის რადარი და ფარები ძვირია შეცვლისას.",
            ],
            "pre_buy_check": "შეამოწმე ტურბინის სიმშრალე და აირბაგების მდგომარეობა.",
        },
    ),
    (
        "honda",
        "civic",
        {
            "reliability_score": "მაღალი",
            "parts_availability_ge": "ძალიან კარგი",
            "known_issues": [
                "1.5T ტურბო ძრავზე ზეთის ბენზინით გაზავება მოკლე დისტანციებზე.",
                "კონდენციონერის კონდენსერის/კომპრესორის ხშირი გაჟონვა (2016–2021).",
            ],
            "pre_buy_check": "გადაამოწმე ზეთის დონე/სუნი და კონდენციონერის მუშაობა.",
        },
    ),
    (
        "honda",
        "accord",
        {
            "reliability_score": "მაღალი",
            "parts_availability_ge": "ძალიან კარგი",
            "known_issues": [
                "1.5T ძრავზე ზეთის გაზავება და იშვიათად გალოვკის პრაკლადკის პრობლემა.",
                "2.0T ვერსია გაცილებით გამძლეა, თუმცა ფრონტალური ნაწილები ძვირია.",
            ],
            "pre_buy_check": "დააზუსტე ძრავის მოცულობა (1.5T vs 2.0T vs ჰიბრიდი) და შეამოწმე გაგრილების სისტემა.",
        },
    ),
    (
        "honda",
        "cr-v",
        {
            "reliability_score": "მაღალი",
            "parts_availability_ge": "კარგი",
            "known_issues": [
                "1.5T ძრავზე ზეთის ბენზინით გაზავება ცივ კლიმატში.",
                "CVT კოლოფის სენსიტიურობა ზეთის შეცვლის ინტერვალებზე.",
            ],
            "pre_buy_check": "გადაამოწმე VIN-ით კონდენციონერისა და საწვავის ტუმბოს recall-ები.",
        },
    ),
    (
        "hyundai",
        "elantra",
        {
            "reliability_score": "საშუალო",
            "parts_availability_ge": "ძალიან კარგი",
            "known_issues": [
                "Nu 2.0 / 1.8 ძრავებზე ცილინდრების ნაკაწრები და ზეთის მოხმარება.",
                "2019+ IVT (CVT) კოლოფზე საჭიროა ზეთის რეგულარული შეცვლა.",
                "აშშ-ის უსაფრთხოების (იმობილაიზერის) არარსებობის გამო ხშირია გატაცების/ქურდობის ლოტები.",
            ],
            "pre_buy_check": "შეამოწმე ძრავის ხმა ცივ სტარტზე და საკეტის/საჭის სვეტის დაზიანება.",
        },
    ),
    (
        "hyundai",
        "sonata",
        {
            "reliability_score": "საშუალო",
            "parts_availability_ge": "კარგი",
            "known_issues": [
                "2.4 GDI (Theta II) ძრავზე ზეთის მოხმარება და საკისრების/კლადების რისკი.",
                "ზოგ მოდელზე ქურდობის მცდელობით დაზიანებული საჭის საკეტი.",
            ],
            "pre_buy_check": "აუცილებლად გადაამოწმე VIN-ით Hyundai-ის ძრავის recall და ზეთის სერვისი.",
        },
    ),
    (
        "hyundai",
        "tucson",
        {
            "reliability_score": "საშუალო",
            "parts_availability_ge": "კარგი",
            "known_issues": [
                "2.4 GDI ძრავზე ზეთის მომატებული მოხმარება.",
                "1.6T DCT კოლოფის ცვეთა ქალაქის საცობებში.",
            ],
            "pre_buy_check": "შეამოწმე ძრავის მდგომარეობა და კოლოფის ტიპი (ავტომატი vs DCT).",
        },
    ),
    (
        "kia",
        "optima",
        {
            "reliability_score": "საშუალო",
            "parts_availability_ge": "კარგი",
            "known_issues": [
                "2.4 GDI / 2.0T (Theta II) ძრავების ცნობილი რისკი და ზეთის ჭამა.",
                "სალონის გატაცების მცდელობის კვალი გასაღებიან ვერსიებზე.",
            ],
            "pre_buy_check": "შეამოწმე კოლოფი და ძრავის სერვისის ისტორია Carfax-ში.",
        },
    ),
    (
        "kia",
        "k5",
        {
            "reliability_score": "საშუალო",
            "parts_availability_ge": "კარგი",
            "known_issues": [
                "1.6T ძრავზე ზეთის ხშირი შეცვლის აუცილებლობა.",
                "წინა LED ფარები და რადარი შედარებით ძვირია.",
            ],
            "pre_buy_check": "გადაამოწმე წინა ბამპერის ქვეშ რადარისა და რადიატორების მთლიანობა.",
        },
    ),
    (
        "kia",
        "forte",
        {
            "reliability_score": "საშუალო",
            "parts_availability_ge": "კარგი",
            "known_issues": [
                "2.0 MPI ძრავი შედარებით მარტივია, მაგრამ IVT კოლოფი რეგულარულ ზეთს ითხოვს.",
                "ქურდობის/ვანდალიზმის ლოტები გასაღებით დაქოქვად ვერსიებზე.",
            ],
            "pre_buy_check": "შეამოწმე აუქციონის აღწერაში „Theft“ / „Vandalism“ და საჭის სვეტი.",
        },
    ),
    (
        "kia",
        "sportage",
        {
            "reliability_score": "საშუალო",
            "parts_availability_ge": "კარგი",
            "known_issues": [
                "2.4 GDI ძრავზე ზეთის მოხმარება და ნაკაწრების რისკი.",
                "სამუხრუჭე და ელექტროობის recall-ები ზოგ წლებზე.",
            ],
            "pre_buy_check": "გადაამოწმე VIN recall სტატუსი და ძრავის ვიდეო-ხმა.",
        },
    ),
    (
        "subaru",
        "crosstrek",
        {
            "reliability_score": "საშუალო",
            "parts_availability_ge": "კარგი",
            "known_issues": [
                "CVT (Lineartronic) კოლოფის სოლენოიდები და ზეთის სითხის დროული შეცვლა.",
                "FB20 ოპოზიტურ ძრავზე ზეთის ჟონვა (cam carrier) და მოხმარება.",
            ],
            "pre_buy_check": "შეამოწმე ზეთის კვალი ძრავის ქვეშ და სავალი ნაწილი (AWD სიმეტრია).",
        },
    ),
    (
        "subaru",
        "forester",
        {
            "reliability_score": "საშუალო",
            "parts_availability_ge": "კარგი",
            "known_issues": [
                "CVT კოლოფის რესურსი დამოკიდებულია სერვისზე.",
                "ძრავის ზეთის ჟონვა და თერმოკონტროლის სარქვლის (TCV) გაფუჭება 2019–2021 წლებში.",
            ],
            "pre_buy_check": "შეამოწმე EyeSight კამერის კალიბრაცია საქარე მინის შეცვლის შემთხვევაში.",
        },
    ),
    (
        "subaru",
        "outback",
        {
            "reliability_score": "საშუალო",
            "parts_availability_ge": "კარგი",
            "known_issues": [
                "CVT გადაცემათა კოლოფისა და ზეთის გაგრილების სენსიტიურობა.",
                "გალოვკის/ზეთის ჟონვა ძველ FB25 ძრავებზე და დიდი მულტიმედია ეკრანის ბაგები.",
            ],
            "pre_buy_check": "გადაამოწმე ძრავის ქვედა სიმშრალე და ზეთის სერვისის სიხშირე.",
        },
    ),
    (
        "nissan",
        "altima",
        {
            "reliability_score": "ყურადღება საჭიროა",
            "parts_availability_ge": "კარგი",
            "known_issues": [
                "Jatco CVT კოლოფის ხშირი დაზიანება 120–160 ათ. კმ-ზე.",
                "VC-Turbo (2.0T) ძრავი რთული და ძვირია სარემონტოდ.",
            ],
            "pre_buy_check": "გამოყავი დამატებითი ბუფერი CVT კოლოფის დიაგნოსტიკისა და ზეთისთვის.",
        },
    ),
    (
        "nissan",
        "rogue",
        {
            "reliability_score": "ყურადღება საჭიროა",
            "parts_availability_ge": "კარგი",
            "known_issues": [
                "Jatco CVT კოლოფის გადახურება და გაცვეთა.",
                "2022+ 1.5T 3-ცილინდრიანი ძრავის რესურსის რისკები.",
            ],
            "pre_buy_check": "გადაამოწმე Carfax-ში კოლოფის სერვისი და არ იყიდო მაღალი გარბენის CVT შემოწმების გარეშე.",
        },
    ),
    (
        "ford",
        "focus",
        {
            "reliability_score": "ყურადღება საჭიროა",
            "parts_availability_ge": "კარგი",
            "known_issues": [
                "PowerShift (DPS6) რობოტ-კოლოფის სერიოზული და ხშირი პრობლემები.",
                "სალონის ელექტროობისა და გაგრილების მცირე ხარვეზები.",
            ],
            "pre_buy_check": "უმჯობესია მექანიკა ან კლასიკური ავტომატი — PowerShift-ზე სარემონტო ხარჯი მაღალია.",
        },
    ),
    (
        "ford",
        "fusion",
        {
            "reliability_score": "საშუალო",
            "parts_availability_ge": "კარგი",
            "known_issues": [
                "1.5 / 1.6 EcoBoost ძრავებზე ანტიფრიზის ცილინდრში მოხვედრა.",
                "2.5 ატმოსფერული და ჰიბრიდ ვერსიები გაცილებით გამძლეა.",
            ],
            "pre_buy_check": "უპირატესობა მიანიჭე 2.5L ან Hybrid ვერსიას; EcoBoost-ზე შეამოწმე ანტიფრიზის დონე.",
        },
    ),
    (
        "ford",
        "escape",
        {
            "reliability_score": "საშუალო",
            "parts_availability_ge": "კარგი",
            "known_issues": [
                "1.5 / 1.6 EcoBoost ძრავზე გაგრილების სითხის გაჟონვა ბლოკში.",
                "6F35 ავტომატიკის რესურსი დამოკიდებულია ზეთის შეცვლაზე.",
            ],
            "pre_buy_check": "გადაამოწმე ძრავის კოდი და ანტიფრიზის სითხის სისუფთავე.",
        },
    ),
    (
        "ford",
        "mustang",
        {
            "reliability_score": "საშუალო",
            "parts_availability_ge": "კარგი",
            "known_issues": [
                "2.3 EcoBoost ძრავზე აგრესიული ექსპლუატაციის შემდეგ გალოვკის პრაკლადკის რისკი.",
                "უკანა სავალი ნაწილისა და საბარგულის დაზიანებები ხშირია აუქციონზე.",
            ],
            "pre_buy_check": "შეამოწმე ჩარჩოს/უკანა პანელის გეომეტრია და ძრავის მოდიფიკაციები.",
        },
    ),
    (
        "chevrolet",
        "cruze",
        {
            "reliability_score": "ყურადღება საჭიროა",
            "parts_availability_ge": "ძალიან კარგი",
            "known_issues": [
                "1.4T ძრავზე გაგრილების სისტემის პლასტმასის მილებისა და ტურბინის გაჟონვა.",
                "PCV სარქვლისა და კლაპნების ხუფის მემბრანის გაფუჭება.",
            ],
            "pre_buy_check": "ნაწილები იაფია, მაგრამ აუცილებლად გადაამოწმე გაგრილების სისტემა და ტურბინა.",
        },
    ),
    (
        "chevrolet",
        "malibu",
        {
            "reliability_score": "საშუალო",
            "parts_availability_ge": "კარგი",
            "known_issues": [
                "1.5T ძრავზე ვაკუუმის ტუმბო და ტურბინის მილები.",
                "CVT კოლოფის სენსიტიურობა ზეთის შეცვლის ინტერვალებზე.",
            ],
            "pre_buy_check": "შეამოწმე აუქციონის ფოტოებზე გაგრილების ბაჩოკი და ძრავის კომპარტმენტი.",
        },
    ),
    (
        "bmw",
        "330",
        {
            "reliability_score": "საშუალო",
            "parts_availability_ge": "კარგი",
            "known_issues": [
                "B48 ძრავი (2019+) ბევრად გამძლეა N20-ზე, მაგრამ გაგრილების პლასტმასის მილები იბზარება.",
                "ზეთის ფილტრის კორპუსისა და პომპის გაჟონვა 80–120 ათ. კმ-ზე.",
            ],
            "pre_buy_check": "თუ 2012–2016 (N20) მოდელია, გადაამოწმე ცეპის (timing chain) შეცვლის ისტორია.",
        },
    ),
    (
        "bmw",
        "328",
        {
            "reliability_score": "ყურადღება საჭიროა",
            "parts_availability_ge": "კარგი",
            "known_issues": [
                "N20/N26 ძრავზე ცნობილი ცეპისა (timing chain) და ნატაჟიტელის პრობლემა.",
                "ზეთის ჟონვა კლაპნების ხუფიდან და ფილტრის კორპუსიდან.",
            ],
            "pre_buy_check": "ბიდამდე გაითვალისწინე ცეპის პრევენციული შეცვლის ბიუჯეტი (~$700–$1,100).",
        },
    ),
    (
        "bmw",
        "x5",
        {
            "reliability_score": "საშუალო",
            "parts_availability_ge": "ძვირი",
            "known_issues": [
                "გაგრილების სისტემა, პნევმო-დაკიდება და xDrive რაზდატკა.",
                "B58 ძრავი გამძლეა, ხოლო V8 (N63) მოითხოვს დიდ სერვისის ბიუჯეტს.",
            ],
            "pre_buy_check": "შეამოწმე ძრავის ტიპი (უპირატესობა B58/3.0L) და ორიგინალი ფარების ფასი.",
        },
    ),
    (
        "bmw",
        "x3",
        {
            "reliability_score": "საშუალო",
            "parts_availability_ge": "კარგი",
            "known_issues": [
                "გაგრილების პლასტმასის მილებისა და ზეთის ფილტრის კორპუსის გაჟონვა.",
                "ძველ N20 ვერსიებზე ცეპის ცვეთის რისკი.",
            ],
            "pre_buy_check": "გადაამოწმე B48/N20 ძრავის კოდი და სავალი ნაწილის მდგომარეობა.",
        },
    ),
    (
        "mercedes-benz",
        "c300",
        {
            "reliability_score": "საშუალო",
            "parts_availability_ge": "ძვირი",
            "known_issues": [
                "M274 ძრავზე (2015–2018) პორშენისა და PCV სარქვლის პრობლემა.",
                "სალონის ელექტროობა და LED ფარების მაღალი ფასი.",
            ],
            "pre_buy_check": "გადაამოწმე ძრავის სერვისის ისტორია და ფრონტალური დაზიანებისას ფარების ღირებულება.",
        },
    ),
    (
        "tesla",
        "model 3",
        {
            "reliability_score": "მაღალი",
            "parts_availability_ge": "კარგი",
            "known_issues": [
                "წინა ზედა ბერკეტების ხმაური (control arms) და საკიდარის ცვეთა.",
                "კუზაოს ნაწილების, შუშისა და კამერების კალიბრაციის შედარებით მაღალი ფასი.",
            ],
            "pre_buy_check": "გადაამოწმე დამტენის პორტი, აირბაგები და სტატუსი (Supercharger ბლოკის რისკი Salvage-ზე).",
        },
    ),
    (
        "tesla",
        "model y",
        {
            "reliability_score": "მაღალი",
            "parts_availability_ge": "კარგი",
            "known_issues": [
                "წინა სავალი ნაწილი და საბურავების სწრაფი ცვეთა.",
                "უკანა კუზაოსა და მეგა-კასტინგის დაზიანების ძვირი შეკეთება.",
            ],
            "pre_buy_check": "დარწმუნდი, რომ დაზიანება არ ეხება ბატარეის ქვედა კორპუსს და ალუმინის კონსტრუქციას.",
        },
    ),
    (
        "mazda",
        "cx-5",
        {
            "reliability_score": "მაღალი",
            "parts_availability_ge": "კარგი",
            "known_issues": [
                "Skyactiv 2.5 ძრავი ძალიან გამძლეა, თუმცა 2018–2020 წლებში იყო გალოვკის ბზარის იშვიათი შემთხვევები.",
                "თხელი საღებავი და კუზაოს ნაწილების შედარებით მაღალი ფასი.",
            ],
            "pre_buy_check": "შეამოწმე ანტიფრიზის კვალი და ფარების/რადარის მდგომარეობა.",
        },
    ),
    (
        "mazda",
        "3",
        {
            "reliability_score": "მაღალი",
            "parts_availability_ge": "კარგი",
            "known_issues": [
                "კლასიკური 6-სიჩქარიანი ავტომატი და Skyactiv ძრავი გამძლეა.",
                "უკანა ხედვის სარკეებისა და ელექტრო-მუხრუჭის წვრილი ხარვეზები.",
            ],
            "pre_buy_check": "გადაამოწმე წინა ბამპერისა და რადიატორის სამაგრის მთლიანობა.",
        },
    ),
    (
        "volkswagen",
        "jetta",
        {
            "reliability_score": "საშუალო",
            "parts_availability_ge": "კარგი",
            "known_issues": [
                "1.4T/1.8T ძრავებზე წყლის ტუმბო და ელექტროობის წვრილი შეცდომები.",
                "ზეთის რეგულარული შეცვლის გარეშე ტურბინის ცვეთა.",
            ],
            "pre_buy_check": "შეამოწმე წყლის ტუმბოსა და კოლოფის მუშაობა; უპირატესობა მიანიჭე ავტომატს.",
        },
    ),
    (
        "volkswagen",
        "tiguan",
        {
            "reliability_score": "საშუალო",
            "parts_availability_ge": "კარგი",
            "known_issues": [
                "EA888 2.0T ძრავზე წყლის ტუმბო და ზეთის სეპარატორი (PCV).",
                "პანორამული ლუქის სადრენაჟო არხების გაჭედვა (წყლის შეჟონვა).",
            ],
            "pre_buy_check": "შეამოწმე სალონის ხალიჩა სისველეზე და ტურბინის სერვისის ისტორია.",
        },
    ),
    (
        "audi",
        "q5",
        {
            "reliability_score": "საშუალო",
            "parts_availability_ge": "ძვირი",
            "known_issues": [
                "2.0T EA888 ძრავზე წყლის ტუმბო, ზეთის მოხმარება და ცეპის დაჭიმულობა.",
                "DSG/S-tronic კოლოფი მოითხოვს დროულ ზეთის შეცვლას.",
            ],
            "pre_buy_check": "მოითხოვე დიაგნოსტიკა ზეთის წნევასა და ცეპის გაწელვაზე.",
        },
    ),
    (
        "audi",
        "a4",
        {
            "reliability_score": "საშუალო",
            "parts_availability_ge": "ძვირი",
            "known_issues": [
                "წყლის ტუმბო/თერმოსტატი და სავალი ნაწილის ალუმინის ბერკეტები.",
                "2017+ B9 მოდელებზე ბევრად გაუმჯობესებულია ზეთის მოხმარება.",
            ],
            "pre_buy_check": "გადაამოწმე S-tronic კოლოფის სერვისი და ორიგინალი ფარების ღირებულება.",
        },
    ),
]

_BRAND_FALLBACKS: dict[str, dict[str, Any]] = {
    "toyota": {
        "reliability_score": "მაღალი",
        "parts_availability_ge": "ძალიან კარგი",
        "known_issues": [
            "ზოგადად მაღალი გამძლეობა — მთავარი რისკი აუქციონის დამალული დაზიანებაა.",
            "მაღალ გარბენზე შეამოწმე წყლის ტუმბო და ზეთის მოხმარება.",
        ],
        "pre_buy_check": "გადაამოწმე VIN ისტორია (Carfax) და ჟანგის ნიშნები ძირზე.",
    },
    "lexus": {
        "reliability_score": "მაღალი",
        "parts_availability_ge": "კარგი",
        "known_issues": [
            "ტექნიკურად ძალიან გამძლეა, თუმცა კუზაოსა და ფარების ნაწილები ძვირია.",
            "ჰიბრიდულ მოდელებზე შეამოწმე ბატარეის გაგრილების ფილტრი.",
        ],
        "pre_buy_check": "ფრონტალური დარტყმისას წინასწარ გადაამოწმე ორიგინალი ფარების ფასი.",
    },
    "honda": {
        "reliability_score": "მაღალი",
        "parts_availability_ge": "ძალიან კარგი",
        "known_issues": [
            "1.5T ძრავზე ყურადღება მიაქციე ზეთის გაზავებას და კონდენციონერის კონდენსერს.",
            "CVT კოლოფზე აუცილებელია ზეთის დროული შეცვლა.",
        ],
        "pre_buy_check": "გადაამოწმე ზეთის სუნი/დონე და recall-ები VIN კოდით.",
    },
    "hyundai": {
        "reliability_score": "საშუალო",
        "parts_availability_ge": "კარგი",
        "known_issues": [
            "GDI ძრავებზე შეამოწმე ზეთის მოხმარება და recall-ების სტატუსი.",
            "გასაღებით დაქოქვად ვერსიებზე ხშირია ქურდობის მცდელობის დაზიანებები.",
        ],
        "pre_buy_check": "შეამოწმე ძრავის ხმა ცივ სტარტზე და საჭის საკეტის მდგომარეობა.",
    },
    "kia": {
        "reliability_score": "საშუალო",
        "parts_availability_ge": "კარგი",
        "known_issues": [
            "2.0/2.4 GDI ძრავებზე ზეთის მომატებული მოხმარება.",
            "ხშირია Theft/Vandalism სტატუსის მქონე ლოტები.",
        ],
        "pre_buy_check": "გადაამოწმე Carfax-ში სერვისი და ძრავის recall სტატუსი.",
    },
    "subaru": {
        "reliability_score": "საშუალო",
        "parts_availability_ge": "კარგი",
        "known_issues": [
            "CVT კოლოფის სერვისი და ოპოზიტური ძრავიდან ზეთის ჟონვა.",
            "EyeSight სისტემის კალიბრაცია მინის შეცვლის შემდეგ.",
        ],
        "pre_buy_check": "შეამოწმე ძრავის ქვედა სიმშრალე და ზეთის დონე.",
    },
    "nissan": {
        "reliability_score": "ყურადღება საჭიროა",
        "parts_availability_ge": "კარგი",
        "known_issues": [
            "Jatco CVT გადაცემათა კოლოფის შეზღუდული რესურსი.",
            "სავალი ნაწილისა და სენსორების წვრილი ხარვეზები.",
        ],
        "pre_buy_check": "CVT კოლოფისთვის დაამატე ფინანსური ბუფერი და შეამოწმე სერვისის ისტორია.",
    },
    "bmw": {
        "reliability_score": "საშუალო",
        "parts_availability_ge": "ძვირი",
        "known_issues": [
            "გაგრილების სისტემის პლასტმასის დეტალები და ზეთის ჟონვა.",
            "სერვისისა და ორიგინალი ნაწილების მაღალი ღირებულება.",
        ],
        "pre_buy_check": "ბიდამდე დააზუსტე ძრავის კოდი (მაგ. N20 vs B48) და შეამოწმე აირბაგები.",
    },
    "mercedes-benz": {
        "reliability_score": "საშუალო",
        "parts_availability_ge": "ძვირი",
        "known_issues": [
            "ელექტროობის, სენსორებისა და პნევმო-ელემენტების ძვირი სერვისი.",
            "კუზაოსა და LED ფარების მაღალი ფასი.",
        ],
        "pre_buy_check": "გადაამოწმე Carfax სერვისი და წინა ფარების/რადარის ღირებულება.",
    },
    "audi": {
        "reliability_score": "საშუალო",
        "parts_availability_ge": "ძვირი",
        "known_issues": [
            "წყლის ტუმბო/PCV სარქველი და ზეთის მოხმარება მაღალ გარბენზე.",
            "DSG/S-tronic კოლოფის სავალდებულო სერვისი.",
        ],
        "pre_buy_check": "მოითხოვე ზეთის ჟონვებისა და კოლოფის დიაგნოსტიკა.",
    },
    "tesla": {
        "reliability_score": "მაღალი",
        "parts_availability_ge": "კარგი",
        "known_issues": [
            "სავალი ნაწილის ბერკეტები და საბურავების სწრაფი ცვეთა.",
            "კუზაოს ნაწილებისა და კამერების კალიბრაციის მაღალი ფასი.",
        ],
        "pre_buy_check": "გადაამოწმე ბატარეის დაზიანების არარსებობა და Supercharger სტატუსი.",
    },
}

_DEFAULT_PROFILE: dict[str, Any] = {
    "reliability_score": "საშუალო",
    "parts_availability_ge": "კარგი",
    "known_issues": [
        "აუქციონის ფოტოებზე შესაძლოა არ ჩანდეს ფარული მექანიკური დაზიანება.",
        "ყურადღება მიაქციე ზეთის სერვისის ისტორიასა და სავალი ნაწილის მდგომარეობას.",
    ],
    "pre_buy_check": "ბიდამდე გადაამოწმე Carfax/AutoCheck და თბილისში ძირითადი ნაწილების ფასი.",
}


_HYBRID_ISSUE_MARKERS = ("ჰიბრიდ", "ბატარე", "ინვერტორ", "cablegate")


def _filter_issues_for_fuel(
    issues: list[str],
    model: str | None,
    fuel_type: str | None,
) -> list[str]:
    """Exclude hybrid-only reliability bullets when the selected car is non-hybrid petrol/diesel."""
    ft = (fuel_type or "").strip().lower()
    mdl = (model or "").strip().lower()
    if ft in {"", "hybrid", "electric"} or "hybrid" in mdl or "prius" in mdl:
        return list(issues)
    filtered = [
        item for item in issues if not any(marker in item.lower() for marker in _HYBRID_ISSUE_MARKERS)
    ]
    return filtered or [
        "აუქციონის ფოტოებზე შესაძლოა არ ჩანდეს ფარული მექანიკური დაზიანება.",
    ]


def get_model_reliability(
    make: str | None,
    model: str | None,
    fuel_type: str | None = None,
) -> dict[str, Any]:
    """Return practical Georgian reliability notes for a vehicle make/model."""
    mk = (make or "").strip().lower()
    mdl = (model or "").strip().lower()

    if mk and mdl:
        for p_make, p_model, profile in _MODEL_PROFILES:
            if p_make in mk and p_model in mdl:
                return {
                    "matched_scope": "model",
                    "reliability_score": profile["reliability_score"],
                    "parts_availability_ge": profile["parts_availability_ge"],
                    "known_issues": _filter_issues_for_fuel(profile["known_issues"], model, fuel_type),
                    "pre_buy_check": profile["pre_buy_check"],
                }

    if mk:
        for b_key, profile in _BRAND_FALLBACKS.items():
            if b_key in mk:
                return {
                    "matched_scope": "brand",
                    "reliability_score": profile["reliability_score"],
                    "parts_availability_ge": profile["parts_availability_ge"],
                    "known_issues": _filter_issues_for_fuel(profile["known_issues"], model, fuel_type),
                    "pre_buy_check": profile["pre_buy_check"],
                }

    return {
        "matched_scope": "general",
        "reliability_score": _DEFAULT_PROFILE["reliability_score"],
        "parts_availability_ge": _DEFAULT_PROFILE["parts_availability_ge"],
        "known_issues": list(_DEFAULT_PROFILE["known_issues"]),
        "pre_buy_check": _DEFAULT_PROFILE["pre_buy_check"],
    }
