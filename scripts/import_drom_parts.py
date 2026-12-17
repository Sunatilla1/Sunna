"""Импорт запчастей из выгрузки Drom (CSV) в таблицу parts.

Запуск из корня проекта:

    python scripts/import_drom_parts.py data/drom-neftevetka-parts.csv
    python scripts/import_drom_parts.py data/drom-neftevetka-parts.csv --dry-run

Как колонки Drom ложатся на модель Part:

    Артикул        -> part_number  (уникальный номер объявления, по нему ищем дубли)
    Наименование   -> part_name
    Марка          -> brand
    Модель         -> model
    Год            -> year         (первый год из «2015-» или «2008-2020»)
    Двигатель      -> engine
    Новый/БУ       -> category     (состояние: «БУ», «Новый», «Контракт»)
    Перед/Зад,
    Лев/Прав,
    Верх/Низ       -> sub_category (расположение, например «Перед., Прав.»)
    Номер          -> oem          (каталожный OEM-номер, может быть списком)
    Цена           -> price        (0 или пусто -> цена не указана)
    Статус         -> stock        («В наличии» -> 1, иначе 0)
    VIN в выгрузке Drom нет, поэтому vin = NULL.

Повторный запуск не создаёт дублей: строка с тем же артикулом
обновляется. Перед изменением базы делается резервная копия users.db.
"""

import argparse
import csv
import math
import re
import shutil
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.database.db import BASE_DIR, SessionLocal, init_db  # noqa: E402
from src.database.models.part import Part  # noqa: E402

DB_PATH = Path(BASE_DIR) / "users.db"

# Колонки, без которых импорт не имеет смысла.
REQUIRED_COLUMNS = ["Артикул", "Наименование", "Марка", "Модель", "Цена"]

# Разные написания одной марки в выгрузке.
BRAND_ALIASES = {"лада": "LADA"}


def read_csv(path: Path) -> tuple[list[str], list[list[str]]]:
    """Читает CSV в UTF-8 или Windows-1251 (Drom отдаёт cp1251)."""
    raw = path.read_bytes()
    for encoding in ("utf-8-sig", "cp1251"):
        try:
            text = raw.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise ValueError("Не удалось определить кодировку файла")

    first_line = text.split("\n", 1)[0]
    delimiter = ";" if first_line.count(";") >= first_line.count(",") else ","

    rows = list(csv.reader(text.splitlines(), delimiter=delimiter))
    if not rows:
        raise ValueError("Файл пустой")
    header = [name.strip() for name in rows[0]]
    return header, rows[1:]


def parse_year(text: str) -> int | None:
    match = re.search(r"(19|20)\d{2}", text)
    return int(match.group(0)) if match else None


def parse_price(text: str) -> float | None:
    """Цена без пробелов и валюты. 0 -> None (цена не указана)."""
    if not text.strip():
        return None
    cleaned = re.sub(r"[\s ₽]|руб\.?|р\.", "", text, flags=re.IGNORECASE)
    cleaned = cleaned.replace(",", ".")
    if not re.fullmatch(r"\d+(\.\d+)?", cleaned):
        raise ValueError("некорректная цена")
    price = float(cleaned)
    if not math.isfinite(price) or price < 0:
        raise ValueError("некорректная цена")
    return price or None


def clean_numbers(text: str) -> str | None:
    numbers = [n.strip().upper() for n in text.split(",") if n.strip()]
    return ", ".join(dict.fromkeys(numbers)) or None


def canonical_brands(rows: list[dict], existing: list[str]) -> dict[str, str]:
    """Одна марка — одно написание: TOYOTA/Toyota -> как уже в базе,
    иначе самое частое написание в файле."""
    counts: dict[str, Counter] = {}
    for row in rows:
        brand = row["brand"]
        key = BRAND_ALIASES.get(brand.casefold(), brand).casefold()
        counts.setdefault(key, Counter())[brand] += 1

    in_db = {b.casefold(): b for b in existing if b}
    result = {}
    for key, variants in counts.items():
        best = in_db.get(key) or variants.most_common(1)[0][0]
        for variant in variants:
            result[variant] = best
    return result


def parse_rows(header: list[str], rows: list[list[str]]):
    missing = [c for c in REQUIRED_COLUMNS if c not in header]
    if missing:
        raise ValueError("В файле нет колонок: " + ", ".join(missing))

    index = {name: i for i, name in enumerate(header)}

    def get(row: list[str], name: str) -> str:
        i = index.get(name)
        return row[i].strip() if i is not None and i < len(row) else ""

    parsed: dict[str, dict] = {}
    skipped: list[tuple[int, str]] = []
    duplicates = 0

    for line_no, row in enumerate(rows, start=2):
        if not any(cell.strip() for cell in row):
            continue
        if len(row) != len(header):
            skipped.append((line_no, "неверное число колонок"))
            continue

        sku = get(row, "Артикул")
        name = get(row, "Наименование")
        brand = get(row, "Марка")
        if not sku:
            skipped.append((line_no, "нет артикула"))
            continue
        if not name:
            skipped.append((line_no, "нет наименования"))
            continue
        if not brand:
            skipped.append((line_no, "нет марки"))
            continue

        try:
            price = parse_price(get(row, "Цена"))
        except ValueError:
            skipped.append((line_no, "некорректная цена"))
            continue

        position = ", ".join(
            v for v in (
                get(row, "Верх/Низ"),
                get(row, "Перед/Зад"),
                get(row, "Лев/Прав"),
            ) if v
        )
        status = get(row, "Статус").casefold()

        if sku in parsed:
            duplicates += 1  # в файле повтор — берём последнюю строку
        parsed[sku] = {
            "vin": None,
            "brand": brand,
            "model": get(row, "Модель"),
            "year": parse_year(get(row, "Год")),
            "engine": get(row, "Двигатель") or None,
            "category": get(row, "Новый/БУ") or None,
            "sub_category": position or None,
            "part_number": sku,
            "part_name": name[:1].upper() + name[1:],
            "oem": clean_numbers(get(row, "Номер")),
            "price": price,
            "stock": 1 if (not status or "налич" in status) else 0,
        }

    return list(parsed.values()), skipped, duplicates


def backup_database() -> Path | None:
    if not DB_PATH.exists():
        return None
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    target = DB_PATH.with_name(f"users.db.backup-{stamp}")
    shutil.copy2(DB_PATH, target)
    return target


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("csv_path", type=Path, help="CSV-выгрузка Drom")
    parser.add_argument(
        "--dry-run", action="store_true",
        help="только проверить файл, базу не менять",
    )
    args = parser.parse_args()

    if not args.csv_path.exists():
        print(f"Файл не найден: {args.csv_path}")
        return 1

    header, raw_rows = read_csv(args.csv_path)
    rows, skipped, duplicates = parse_rows(header, raw_rows)

    init_db()
    with SessionLocal() as db:
        existing_brands = [b for (b,) in db.query(Part.brand).distinct()]
        brands = canonical_brands(rows, existing_brands)
        for row in rows:
            row["brand"] = brands[row["brand"]]

        if not args.dry_run:
            backup = backup_database()
            if backup:
                print(f"Резервная копия базы: {backup}")

        # Детали Drom — это строки без VIN; ищем их по артикулу.
        current = {
            p.part_number: p
            for p in db.query(Part).filter(Part.vin.is_(None)).all()
            if p.part_number
        }

        created = updated = unchanged = 0
        no_price: list[Part] = []
        try:
            for row in rows:
                part = current.get(row["part_number"])
                if part is None:
                    part = Part(**row)
                    db.add(part)
                    if row["price"] is None:
                        no_price.append(part)
                    created += 1
                    continue
                if all(getattr(part, k) == v for k, v in row.items()):
                    unchanged += 1
                    continue
                for key, value in row.items():
                    setattr(part, key, value)
                updated += 1

            # У колонки price default=0, и при вставке None
            # превращается в 0. Возвращаем «цена не указана».
            db.flush()
            for part in no_price:
                part.price = None

            if args.dry_run:
                db.rollback()
            else:
                db.commit()
        except Exception:
            db.rollback()
            raise

    title = "Проверка (база не изменена)" if args.dry_run else "Готово"
    print(f"{title}. Строк в файле: {len(raw_rows)}")
    print(f"  добавлено:    {created}")
    print(f"  обновлено:    {updated}")
    print(f"  без изменений: {unchanged}")
    print(f"  пропущено:    {len(skipped)}")
    if duplicates:
        print(f"  повторов артикула в файле: {duplicates} (взята последняя строка)")
    for line_no, reason in skipped[:20]:
        print(f"    строка {line_no}: {reason}")
    if len(skipped) > 20:
        print(f"    ... и ещё {len(skipped) - 20}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
