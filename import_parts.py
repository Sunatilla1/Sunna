import csv
import math
import re
from pathlib import Path

from src.database.db import SessionLocal, init_db
from src.database.models.part import Part


CSV_PATH = Path(__file__).resolve().parent / "vin_parts.csv"

REQUIRED = {
    "vin",
    "brand",
    "model",
    "year",
    "engine",
    "category",
    "sub_category",
    "part_number",
    "part_name",
    "oem",
    "price",
    "stock",
}


def read_rows():
    rows = []
    seen = set()

    with CSV_PATH.open(
        "r",
        encoding="utf-8-sig",
        newline="",
    ) as file:
        reader = csv.DictReader(file)

        missing = REQUIRED - set(reader.fieldnames or [])
        if missing:
            raise ValueError(
                "Нет колонок: " + ", ".join(sorted(missing))
            )

        for row in reader:
            if not any(row.values()):
                continue

            line = reader.line_num

            if None in row or any(
                row.get(name) is None for name in REQUIRED
            ):
                raise ValueError(
                    f"Неправильное количество полей, строка {line}"
                )

            vin = row["vin"].strip().upper()
            number = row["part_number"].strip()

            if not re.fullmatch(r"[A-HJ-NPR-Z0-9]{17}", vin):
                raise ValueError(f"Некорректный VIN, строка {line}")

            if not number:
                raise ValueError(f"Нет артикула, строка {line}")

            key = (vin, number.upper())

            if key in seen:
                raise ValueError(
                    f"Повтор VIN и артикула, строка {line}"
                )
            seen.add(key)

            try:
                year = int(row["year"].strip())
                price = float(row["price"].strip())
                stock = int(row["stock"].strip())
            except ValueError as exc:
                raise ValueError(
                    f"Проверьте year, price, stock в строке {line}"
                ) from exc

            if not math.isfinite(price) or price < 0 or stock < 0:
                raise ValueError(
                    f"Некорректная цена или остаток, строка {line}"
                )

            oem = row["oem"].strip().lower()
            if oem not in {"true", "false"}:
                raise ValueError(
                    f"OEM должен быть true или false, строка {line}"
                )

            rows.append({
                "vin": vin,
                "brand": row["brand"].strip(),
                "model": row["model"].strip(),
                "year": year,
                "engine": row["engine"].strip(),
                "category": row["category"].strip(),
                "sub_category": row["sub_category"].strip(),
                "part_number": number,
                "part_name": row["part_name"].strip(),
                "oem": oem,
                "price": price,
                "stock": stock,
            })

    return rows


def main():
    # Сначала проверяем весь CSV, затем изменяем базу.
    rows = read_rows()
    init_db()

    created = 0
    updated = 0

    with SessionLocal() as db:
        try:
            for row in rows:
                matches = (
                    db.query(Part)
                    .filter(
                        Part.vin == row["vin"],
                        Part.part_number == row["part_number"],
                    )
                    .all()
                )

                if len(matches) > 1:
                    raise ValueError(
                        "В базе уже есть дубликаты: "
                        f"{row['vin']} / {row['part_number']}"
                    )

                if matches:
                    part = matches[0]
                    updated += 1
                else:
                    part = Part()
                    db.add(part)
                    created += 1

                for name, value in row.items():
                    setattr(part, name, value)

            db.commit()

        except Exception:
            db.rollback()
            raise

    print(f"Создано: {created}; обновлено: {updated}")


if __name__ == "__main__":
    main()
import csv
import math
import re
from pathlib import Path

from src.database.db import SessionLocal, init_db
from src.database.models.part import Part

CSV_PATH = Path(__file__).resolve().parent / "vin_parts.csv"

REQUIRED = {
    "vin",
    "brand",
    "model",
    "year",
    "engine",
    "category",
    "sub_category",
    "part_number",
    "part_name",
    "oem",
    "price",
    "stock",
}


def read_rows() -> list[dict]:
    rows = []
    seen = set()

    with CSV_PATH.open(
        "r", encoding="utf-8-sig", newline=""
    ) as file:
        reader = csv.DictReader(file)

        missing = REQUIRED - set(reader.fieldnames or [])
        if missing:
            raise ValueError(
                "Нет колонок: " + ", ".join(sorted(missing))
            )

        for row in reader:
            if not any(row.values()):
                continue

            line = reader.line_num

            if None in row or any(
                row.get(name) is None for name in REQUIRED
            ):
                raise ValueError(
                    f"Неправильное количество полей, строка {line}"
                )

            vin = row["vin"].strip().upper()
            number = row["part_number"].strip()

            if not re.fullmatch(r"[A-HJ-NPR-Z0-9]{17}", vin):
                raise ValueError(
                    f"Некорректный VIN, строка {line}"
                )

            if not number:
                raise ValueError(
                    f"Нет артикула, строка {line}"
                )

            key = (vin, number.upper())

            if key in seen:
                raise ValueError(
                    f"Повтор VIN и артикула, строка {line}"
                )
            seen.add(key)

            try:
                year = int(row["year"].strip())
                price = float(row["price"].strip())
                stock = int(row["stock"].strip())
            except ValueError as exc:
                raise ValueError(
                    f"Проверьте year, price, stock, строка {line}"
                ) from exc

            if (
                not math.isfinite(price)
                or price < 0
                or stock < 0
            ):
                raise ValueError(
                    f"Некорректная цена или остаток, строка {line}"
                )

            oem = row["oem"].strip().lower()
            if oem not in {"true", "false"}:
                raise ValueError(
                    f"OEM должен быть true или false, строка {line}"
                )

            rows.append(
                {
                    "vin": vin,
                    "brand": row["brand"].strip(),
                    "model": row["model"].strip(),
                    "year": year,
                    "engine": row["engine"].strip(),
                    "category": row["category"].strip(),
                    "sub_category": row["sub_category"].strip(),
                    "part_number": number,
                    "part_name": row["part_name"].strip(),
                    "oem": oem,
                    "price": price,
                    "stock": stock,
                }
            )

    return rows


def main() -> None:
    rows = read_rows()
    init_db()

    created = 0
    updated = 0

    with SessionLocal() as db:
        try:
            for row in rows:
                matches = (
                    db.query(Part)
                    .filter(
                        Part.vin == row["vin"],
                        Part.part_number == row["part_number"],
                    )
                    .all()
                )

                if len(matches) > 1:
                    raise ValueError(
                        "Дубликаты в базе: "
                        f"{row['vin']} / {row['part_number']}"
                    )

                if matches:
                    part = matches[0]
                    updated += 1
                else:
                    part = Part()
                    db.add(part)
                    created += 1

                for name, value in row.items():
                    setattr(part, name, value)

            db.commit()

        except Exception:
            db.rollback()
            raise

    print(f"Создано: {created}; обновлено: {updated}")


if __name__ == "__main__":
    main()
