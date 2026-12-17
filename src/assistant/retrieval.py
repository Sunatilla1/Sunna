"""Поиск деталей в базе данных для AI-ассистента.

Ассистент отвечает только по тому, что нашлось здесь.
Если поиск ничего не вернул, модель не вызывается вовсе.
"""

import difflib
import re
from dataclasses import dataclass, field

from sqlalchemy.orm import Session

from src.database.models.part import Part

VIN_RE = re.compile(r"\b([A-HJ-NPR-Z0-9]{17})\b")
# Похоже на артикул: латиница/цифры/дефис, минимум 5 символов и хотя бы одна цифра.
PART_NUMBER_RE = re.compile(r"\b(?=[A-Z0-9-]*\d)([A-Z0-9-]{5,})\b")

# Сколько записей максимум отдаём модели.
MAX_RECORDS = 25

# Русские названия -> слова из английского названия детали в базе.
# Порядок важен: сначала более конкретные фразы.
RU_TERMS: list[tuple[str, str]] = [
    (r"датчик\w*\s+давлени\w*\s+масл\w*", "oil pressure sensor"),
    (r"датчик\w*\s+(?:положени\w*\s+)?коленвал\w*|дпкв", "crankshaft position sensor"),
    (r"лямбда\w*|кислородн\w*\s+датчик\w*|датчик\w*\s+кислород\w*", "oxygen sensor"),
    (r"масл\w*\s+фильтр\w*|фильтр\w*\s+масл\w*", "oil filter"),
    (r"воздушн\w*\s+фильтр\w*|фильтр\w*\s+воздуш\w*", "air filter"),
    (r"салонн\w*\s+фильтр\w*|фильтр\w*\s+салон\w*", "cabin filter"),
    (r"топливн\w*\s+фильтр\w*|фильтр\w*\s+топлив\w*", "fuel filter"),
    (r"тнвд|(?:топливн\w*\s+)?насос\w*\s+высок\w*\s+давлени\w*", "high pressure fuel pump"),
    (r"топливн\w*\s+насос\w*|бензонасос\w*", "fuel pump"),
    (r"форсунк\w*|инжектор\w*", "fuel injector"),
    (r"тормозн\w*\s+колодк\w*|колодк\w*", "brake pads"),
    (r"тормозн\w*\s+диск\w*|диск\w*\s+тормоз\w*", "brake disc"),
    (r"патрубок\w*\s+радиатор\w*|шланг\w*\s+радиатор\w*", "radiator hose"),
    (r"патруб\w*|шланг\w*", "hose"),
    (r"радиатор\w*", "radiator"),
    (r"термостат\w*", "thermostat"),
    (r"свеч\w*", "spark plug"),
    (r"амортизатор\w*|аморт\w*", "shock absorber"),
    (r"ступиц\w*", "wheel hub"),
    (r"рычаг\w*", "arm"),
    (r"ремн\w*|ремень", "belt"),
    (r"фильтр\w*", "filter"),
    (r"датчик\w*", "sensor"),
    (r"тормоз\w*", "brake"),
    (r"насос\w*", "pump"),
]

# Уточнения положения: применяются, только если что-то остаётся.
RU_POSITIONS: list[tuple[str, str]] = [
    (r"\bпередн\w*", "front"),
    (r"\bзадн\w*", "rear"),
    (r"\bверхн\w*", "upper"),
    (r"\bнижн\w*", "lower"),
    (r"\bправ(?:ый|ая|ое|ого|ую|ой|ых|ые)\b|\bсправа\b", "rh"),
    (r"\bлев(?:ый|ая|ое|ого|ую|ой|ых|ые)\b|\bслева\b", "lh"),
]

# Те же положения в колонке sub_category («Перед., Прав.»).
POSITION_STEMS = {
    "front": "перед", "rear": "зад", "upper": "верх",
    "lower": "низ", "rh": "прав", "lh": "лев",
}


def _oem_numbers(oem: str | None) -> set[str]:
    """OEM-номера из колонки oem («52159-0R280, 52159-0R290»)."""
    return {n.strip().upper() for n in (oem or "").split(",") if n.strip()}


# Русское написание марок и моделей -> как в базе.
RU_VEHICLE_ALIASES: list[tuple[str, str]] = [
    (r"\bт[оа]й?[оёе]т\w*", "toyota"),
    (r"камри", "camry"),
    (r"бмв|бэмвэ", "bmw"),
    (r"5\s*-?\s*(?:серии|серия|series)|пятёрк\w*|пятерк\w*", "5-series"),
    (r"порше|порш", "porsche"),
]


# Марки, которых может не быть в базе: если названа такая —
# не подставляем детали от других машин.
KNOWN_BRANDS: dict[str, str] = {
    r"лад\w*|ваз|lada|vaz": "Lada",
    r"киа|kia": "Kia",
    r"хенд\w*|хунд\w*|hyundai": "Hyundai",
    r"ниссан\w*|nissan": "Nissan",
    r"мазд\w*|mazda": "Mazda",
    r"хонд\w*|honda": "Honda",
    r"мерседес\w*|мерс|mercedes\w*": "Mercedes-Benz",
    r"ауди|audi": "Audi",
    r"фольксваген\w*|volkswagen|vw": "Volkswagen",
    r"шкод\w*|skoda": "Skoda",
    r"рено|renault": "Renault",
    r"лексус\w*|lexus": "Lexus",
    r"форд\w*|ford": "Ford",
    r"шевроле|chevrolet": "Chevrolet",
    r"мицубиси|митсубиси|mitsubishi": "Mitsubishi",
    r"субару|subaru": "Subaru",
    r"джили|geely": "Geely",
    r"чери|chery": "Chery",
    r"хавал\w*|haval": "Haval",
    r"опел\w*|opel": "Opel",
    r"пежо|peugeot": "Peugeot",
    r"вольво|volvo": "Volvo",
    r"сузуки|suzuki": "Suzuki",
    r"инфинити|infiniti": "Infiniti",
    r"уаз|uaz": "УАЗ",
    r"газел\w*|газ": "ГАЗ",
}

# Слова, которые не описывают деталь и не мешают поиску.
STOP_WORDS = set("""
привет здравствуйте здравствуй добрый доброе день вечер утро спасибо пока
hello hi hey thanks please
есть ли у вас для на в во и или а но какой какая какое какие каких
сколько стоит стоят стоимость цена цену цены наличии наличие наличию
купить куплю хочу нужен нужна нужно нужны надо ищу ищем подскажите
подскажи пожалуйста можно покажите покажи найди найдите найти подбери
подберите подобрать что по с к от до это мой моя мое моё моей моего мне
меня год года году зажигания двигателя двигатель мотора мотор
оригинал оригинальный оригинальная оригинальные аналог аналоги новый
новая новые машина машину машины машине авто автомобиль автомобиля
автомобилю запчасть запчасти запчастей деталь детали деталей артикул
артикулу номер номеру vin вин тоже еще ещё количество штук шт сейчас
все всё весь вся каталог каталоге магазине магазин тут там здесь
part parts the for and is there do you have what price stock
""".split())


@dataclass
class SearchResult:
    vin: str | None = None
    vin_found: bool = False
    vehicle: dict | None = None
    brand: str | None = None
    model: str | None = None
    # Все модели, подходящие под запрос («Camry XV70» и «CAMRY»).
    models: list[str] = field(default_factory=list)
    terms: list[str] = field(default_factory=list)
    numbers: list[str] = field(default_factory=list)
    missing_numbers: list[str] = field(default_factory=list)
    unknown_brand: str | None = None
    unknown_words: list[str] = field(default_factory=list)
    parts: list[dict] = field(default_factory=list)
    truncated: bool = False

    @property
    def understood(self) -> bool:
        """Удалось ли понять, что именно ищут."""
        return bool(
            self.vin or self.brand or self.model
            or self.terms or self.numbers
            or self.unknown_brand or self.unknown_words
        )


def part_to_dict(part: Part) -> dict:
    return {
        "id": part.id,
        "part_number": part.part_number,
        "part_name": part.part_name,
        "brand": part.brand,
        "model": part.model,
        "year": part.year,
        "engine": part.engine,
        "vin": part.vin,
        "category": part.category,
        "sub_category": part.sub_category,
        "oem": part.oem,
        "price": part.price,
        "stock": part.stock,
    }


def _words(text: str) -> set[str]:
    return set(re.findall(r"[a-zа-я0-9]+", text.casefold().replace("ё", "е")))


def _matches_term(part_name: str, term: str) -> bool:
    name_words = _words(part_name)
    return all(word in name_words for word in term.split())


def _has_cyrillic(text: str) -> bool:
    return bool(re.search(r"[а-яё]", text, re.IGNORECASE))


def _russian_name_pattern(name: str) -> re.Pattern:
    """«Решетка радиатора» -> узнаём и «решетку радиатора».

    Длинные слова сравниваем по основе (без последней гласной),
    короткие («на», «в») — целиком.
    """
    parts = []
    for word in name.split():
        if len(word) >= 4 and _has_cyrillic(word):
            stem = re.sub(r"[аеиоуыэюяйь]$", "", word)
            parts.append(re.escape(stem) + r"\w*")
        else:
            parts.append(re.escape(word) + r"(?!\w)")
    return re.compile(r"(?<!\w)" + r"\s+".join(parts))


def _blank(text: str, start: int, end: int) -> str:
    """Стирает кусок текста пробелами, не сдвигая позиции."""
    return text[:start] + " " * (end - start) + text[end:]


def _extract_terms(
    text: str,
    all_names: list[str],
) -> tuple[list[str], str]:
    terms: list[str] = []
    lowered = text.casefold().replace("ё", "е")

    # Русские названия деталей из базы («Бампер», «Решетка радиатора»).
    # Сначала длинные, чтобы «накладка на бампер» не дала «бампер».
    russian_names = sorted(
        {
            name.casefold().replace("ё", "е").strip()
            for name in all_names
            if _has_cyrillic(name)
        },
        key=len,
        reverse=True,
    )
    name_hits: list[tuple[int, int, str]] = []
    original = lowered
    for name in russian_names:
        match = _russian_name_pattern(name).search(original)
        if match and not any(
            s < match.end() and match.start() < e for s, e, _ in name_hits
        ):
            name_hits.append((match.start(), match.end(), name))

    for pattern, term in RU_TERMS:
        regex = re.compile(pattern)
        match = regex.search(lowered)
        if match:
            # «радиатор» внутри «решетки радиатора» — это не радиатор.
            inside_name = any(
                s <= match.start() and match.end() <= e
                and e - s > match.end() - match.start()
                for s, e, _ in name_hits
            )
            if not inside_name:
                terms.append(term)
            # Убираем найденное, чтобы «масляный фильтр»
            # не дал заодно общий «фильтр».
            lowered = regex.sub(lambda m: " " * len(m.group(0)), lowered)

    for start, end, name in sorted(name_hits):
        terms.append(name)
        lowered = _blank(lowered, start, end)

    # Английские названия, написанные как в базе.
    for name in all_names:
        if _has_cyrillic(name):
            continue
        name_cf = name.casefold()
        if re.search(rf"\b{re.escape(name_cf)}\b", lowered):
            terms.append(name_cf)
            lowered = re.sub(rf"\b{re.escape(name_cf)}\b", " ", lowered)

    english_words = {
        "filter", "pads", "disc", "hose", "radiator", "thermostat",
        "sensor", "pump", "injector", "belt", "arm", "hub",
        "absorber", "plug", "brake",
    }
    for word in re.findall(r"[a-z]+", lowered):
        if word in english_words and not any(word in t for t in terms):
            terms.append(word)
    lowered = re.sub(
        r"\b(?:" + "|".join(sorted(english_words)) + r")\b", " ", lowered
    )

    return list(dict.fromkeys(terms)), lowered


def _vehicle_text(text: str) -> str:
    lowered = text.casefold().replace("ё", "е")
    for pattern, replacement in RU_VEHICLE_ALIASES:
        lowered = re.sub(pattern, f" {replacement} ", lowered)
    # «лексус» -> «lexus», «хавал» -> «haval».
    for pattern, brand_name in KNOWN_BRANDS.items():
        lowered = re.sub(
            rf"\b(?:{pattern})\b", f" {brand_name.casefold()} ", lowered
        )
    return lowered


def _detect_vehicle(
    text: str,
    vehicles: list[tuple[str, str]],
) -> tuple[str | None, list[str]]:
    """Марка и все подходящие модели.

    Одна модель может быть записана по-разному («Camry XV70» и
    «CAMRY»), поэтому возвращаем список.
    """
    lowered = _vehicle_text(text)
    brand = None
    models: list[str] = []

    for vehicle_brand, vehicle_model in vehicles:
        if vehicle_brand and re.search(
            rf"\b{re.escape(vehicle_brand.casefold())}\b", lowered
        ):
            brand = vehicle_brand
    for vehicle_brand, vehicle_model in vehicles:
        if brand and (vehicle_brand or "").casefold() != brand.casefold():
            continue
        # «Camry XV70» узнаём и по «camry», и по «xv70».
        for token in (vehicle_model or "").split():
            token_cf = token.casefold()
            if len(token_cf) >= 3 and re.search(
                rf"(?<![\w-]){re.escape(token_cf)}(?![\w-])", lowered
            ):
                if vehicle_model not in models:
                    models.append(vehicle_model)
                brand = brand or vehicle_brand
                break

    return brand, models


# Правильные написания для исправления опечаток
# («тайота» -> «тойота», «филтр» -> «фильтр»).
TYPO_VOCABULARY = set("""
тойота тойоту тойоты камри бмв порше
фильтр фильтры фильтра масляный масляного воздушный салонный топливный
колодки колодка колодку тормозные тормозной тормоз тормоза диск диски
радиатор радиатора термостат патрубок патрубки шланг свеча свечи
амортизатор амортизаторы ступица ступицу рычаг рычаги ремень ремня
датчик датчики насос бензонасос форсунка форсунки инжектор лямбда
передний передние передняя задний задние задняя левый правый
верхний нижний коленвала давления кислорода
""".split())


def _fix_typos(message: str, extra_words: set[str]) -> str:
    vocabulary = TYPO_VOCABULARY | extra_words

    def fix(match: re.Match) -> str:
        word = match.group(0)
        lowered = word.casefold().replace("ё", "е")
        if (
            len(lowered) < 4
            or lowered in vocabulary
            or lowered in STOP_WORDS
            or any(ch.isdigit() for ch in lowered)
        ):
            return word
        close = difflib.get_close_matches(
            lowered, vocabulary, n=1, cutoff=0.8
        )
        return close[0] if close else word

    return re.sub(r"[A-Za-zА-Яа-яЁё]+", fix, message)


def search_parts(db: Session, message: str) -> SearchResult:
    result = SearchResult()

    db_words: set[str] = set()
    for brand_name, model_name, part_name in (
        db.query(Part.brand, Part.model, Part.part_name).distinct().all()
    ):
        for text in (brand_name, model_name, part_name):
            db_words.update(
                w.casefold()
                for w in re.findall(r"[A-Za-zА-Яа-яЁё]{4,}", text or "")
            )
    message = _fix_typos(message, db_words)
    upper = message.upper()

    # 1. VIN.
    vin_match = VIN_RE.search(upper)
    if vin_match:
        result.vin = vin_match.group(1)
        first = db.query(Part).filter(Part.vin == result.vin).first()
        if first is not None:
            result.vin_found = True
            result.vehicle = {
                "vin": first.vin,
                "brand": first.brand,
                "model": first.model,
                "year": first.year,
                "engine": first.engine,
            }
        upper = upper.replace(result.vin, " ")

    vehicles = [
        (row[0], row[1])
        for row in db.query(Part.brand, Part.model).distinct().all()
    ]
    model_tokens = {
        token.upper()
        for _, model in vehicles
        for token in (model or "").split()
    }

    # 2. Артикулы.
    for candidate in PART_NUMBER_RE.findall(upper):
        if candidate in model_tokens:
            continue
        if sum(ch.isdigit() for ch in candidate) < 2:
            continue
        result.numbers.append(candidate)

    # 3. Марка/модель (если VIN не задан).
    if not result.vin:
        result.brand, result.models = _detect_vehicle(message, vehicles)
        result.model = result.models[0] if result.models else None

    # 4. Названия деталей.
    all_names = [
        row[0] for row in db.query(Part.part_name).distinct().all() if row[0]
    ]
    result.terms, remainder = _extract_terms(message, all_names)

    # Названа марка, которой нет в базе?
    db_brands = {(b or "").casefold() for b, _ in vehicles}
    for pattern, brand_name in KNOWN_BRANDS.items():
        if brand_name.casefold() in db_brands:
            continue
        if re.search(rf"\b(?:{pattern})\b", remainder):
            result.unknown_brand = brand_name
            break

    # Слова, которые мы не распознали (например, «турбина»
    # или модель, которой нет в базе).
    vehicle_words = set()
    for brand_name, model_name in vehicles:
        vehicle_words.update(
            w.casefold() for w in f"{brand_name} {model_name}".split()
        )
    alias_text = remainder
    for pattern, _ in RU_VEHICLE_ALIASES + RU_POSITIONS:
        alias_text = re.sub(pattern, " ", alias_text)
    for pattern in KNOWN_BRANDS:
        alias_text = re.sub(rf"\b(?:{pattern})\b", " ", alias_text)
    for word in re.findall(r"\b[a-zа-я][a-zа-я0-9-]{2,}", alias_text):
        if word in STOP_WORDS or word in vehicle_words:
            continue
        if word.upper() in result.numbers or word.upper() == result.vin:
            continue
        result.unknown_words.append(word)

    if result.unknown_brand:
        # Машины этой марки нет — ничего «похожего» не подставляем.
        return result

    if not result.terms and not result.numbers and result.unknown_words:
        # Спросили про деталь, которую мы не знаем.
        return result

    if (
        result.terms
        and result.brand
        and not result.model
        and result.unknown_words
    ):
        # «Тойота Королла»: марка есть, а такой модели в базе нет.
        return result

    if result.vin and not result.vin_found:
        # VIN нет в базе: ничего не подставляем «похожего».
        return result

    query = db.query(Part)
    if result.vin:
        query = query.filter(Part.vin == result.vin)
    if result.brand:
        query = query.filter(Part.brand == result.brand)
    if result.models:
        query = query.filter(Part.model.in_(result.models))

    candidates = query.all()
    found: list[Part] = []

    if result.numbers:
        for number in result.numbers:
            matched = [
                p for p in candidates
                if (p.part_number or "").upper() == number
                or number in _oem_numbers(p.oem)
            ]
            if matched:
                found.extend(matched)
            else:
                result.missing_numbers.append(number)

    if result.terms:
        by_terms = [
            p for p in candidates
            if any(_matches_term(p.part_name or "", t) for t in result.terms)
        ]
        lowered = message.casefold()
        for pattern, word in RU_POSITIONS:
            if re.search(pattern, lowered):
                stem = POSITION_STEMS[word]
                narrowed = [
                    p for p in by_terms
                    if _matches_term(p.part_name or "", word)
                    or stem in (p.sub_category or "").casefold()
                ]
                if narrowed:
                    by_terms = narrowed
        found.extend(by_terms)
    elif not result.numbers and (result.vin or result.brand or result.model):
        # Спросили про машину без конкретной детали:
        # показываем, что по ней есть в каталоге.
        found.extend(candidates)

    unique: dict[int, Part] = {}
    for part in found:
        unique.setdefault(part.id, part)

    parts = list(unique.values())
    result.truncated = len(parts) > MAX_RECORDS
    result.parts = [part_to_dict(p) for p in parts[:MAX_RECORDS]]
    return result
