import csv
import re
from pathlib import Path


CSV_PATH = (
    Path(__file__).resolve().parent.parent
    / "vin_parts.csv"
)

REQUIRED_COLUMNS = {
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
}


def load_parts() -> list[dict]:
    if not CSV_PATH.is_file():
        raise RuntimeError(
            f"Файл каталога не найден: {CSV_PATH}"
        )

    parts = []

    try:
        with CSV_PATH.open(
            "r",
            encoding="utf-8-sig",
            newline="",
        ) as file:
            reader = csv.DictReader(file)

            columns = set(reader.fieldnames or [])
            missing = REQUIRED_COLUMNS - columns

            if missing:
                raise RuntimeError(
                    "В CSV отсутствуют колонки: "
                    + ", ".join(sorted(missing))
                )

            for row in reader:
                if not any(row.values()):
                    continue

                line_number = reader.line_num

                if None in row:
                    raise RuntimeError(
                        f"Лишние значения в строке {line_number}"
                    )

                if any(row.get(name) is None for name in REQUIRED_COLUMNS):
                    raise RuntimeError(
                        f"Неполная строка CSV: {line_number}"
                    )

                vin = row["vin"].strip().upper()
                part_number = row["part_number"].strip()

                if not re.fullmatch(
                    r"[A-HJ-NPR-Z0-9]{17}",
                    vin,
                ):
                    raise RuntimeError(
                        f"Некорректный VIN в строке {line_number}"
                    )

                if not part_number:
                    raise RuntimeError(
                        "Не указан номер детали "
                        f"в строке {line_number}"
                    )

                year_text = row["year"].strip()

                try:
                    year = int(year_text) if year_text else None
                except ValueError as exc:
                    raise RuntimeError(
                        "Некорректный год "
                        f"в строке {line_number}"
                    ) from exc

                oem_text = row["oem"].strip().lower()

                if oem_text not in {
                    "true", "false", "1", "0", "yes", "no", ""
                }:
                    raise RuntimeError(
                        "Некорректное значение oem "
                        f"в строке {line_number}"
                    )

                parts.append(
                    {
                        "vin": vin,
                        "brand": row["brand"].strip(),
                        "model": row["model"].strip(),
                        "year": year,
                        "engine": row["engine"].strip() or None,
                        "category": row["category"].strip(),
                        "sub_category": row["sub_category"].strip(),
                        "part_number": part_number,
                        "part_name": row["part_name"].strip(),
                        "oem": oem_text in {"true", "1", "yes"},
                    }
                )

    except (OSError, UnicodeError, csv.Error) as exc:
        raise RuntimeError(
            "Не удалось прочитать vin_parts.csv"
        ) from exc

    return parts


def get_parts_by_vin(vin: str) -> list[dict]:
    vin = vin.strip().upper()

    return [
        part
        for part in load_parts()
        if part["vin"] == vin
    ]


def get_vehicle(vin: str) -> dict | None:
    vin = vin.strip().upper()
    parts = get_parts_by_vin(vin)

    if not parts:
        return None

    first = parts[0]

    return {
        "vin": vin,
        "make": first["brand"],
        "brand": first["brand"],
        "model": first["model"],
        "year": first["year"],
        "engine": first["engine"],
        "trim": None,
        "fuel_type": None,
        "drive_type": None,
        "body_class": None,
        "parts": parts,
        "source": "csv",
        "raw": {
            "brand": first["brand"],
            "model": first["model"],
            "year": first["year"],
            "engine": first["engine"],
        },
    }


def get_part(part_number: str) -> dict | None:
    number = part_number.strip().upper()

    return next(
        (
            part
            for part in load_parts()
            if part["part_number"].upper() == number
        ),
        None,
    )
