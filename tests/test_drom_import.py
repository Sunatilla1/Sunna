# test_drom_import.py
# Импорт выгрузки Drom и поиск ассистента по этим деталям.
import sys
from pathlib import Path

import pytest

from src.assistant.retrieval import search_parts
from src.database.models.part import Part

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import import_drom_parts as drom  # noqa: E402

HEADER = [
    "Артикул", "Наименование", "Марка", "Модель", "Год", "Кузов",
    "Двигатель", "Верх/Низ", "Перед/Зад", "Лев/Прав", "Цвет", "Номер",
    "Комментарий", "Цена", "Производитель", "Фото", "Новый/БУ", "Статус",
]


def row(**values):
    data = dict.fromkeys(HEADER, "")
    data.update({"Статус": "В наличии", "Новый/БУ": "БУ"})
    data.update(values)
    return [data[name] for name in HEADER]


def test_parse_rows_maps_columns_and_skips_broken():
    rows = [
        row(**{"Артикул": "1", "Наименование": "фара", "Марка": "TOYOTA",
               "Модель": "RAV4", "Год": "2018-", "Перед/Зад": "Перед.",
               "Лев/Прав": "Прав.", "Номер": "81110-42J10, 81110-42J11",
               "Цена": "12000"}),
        row(**{"Артикул": "", "Наименование": "Бампер", "Марка": "LEXUS"}),
        row(**{"Артикул": "3", "Наименование": "Бампер", "Марка": "LEXUS",
               "Цена": "дорого"}),
        row(**{"Артикул": "4", "Наименование": "Бампер", "Марка": "LEXUS",
               "Цена": "0"}),
        ["5", "обрезанная строка"],
    ]
    parsed, skipped, _ = drom.parse_rows(HEADER, rows)

    assert [p["part_number"] for p in parsed] == ["1", "4"]
    first = parsed[0]
    assert first["part_name"] == "Фара"
    assert first["year"] == 2018
    assert first["sub_category"] == "Перед., Прав."
    assert first["oem"] == "81110-42J10, 81110-42J11"
    assert first["price"] == 12000
    assert first["stock"] == 1
    assert first["vin"] is None
    assert parsed[1]["price"] is None  # 0 -> цена не указана
    assert len(skipped) == 3


def test_brand_spelling_follows_database():
    rows = [{"brand": "TOYOTA"}, {"brand": "Tank"}, {"brand": "TANK"},
            {"brand": "Tank"}]
    brands = drom.canonical_brands(rows, ["Toyota"])
    assert brands == {"TOYOTA": "Toyota", "Tank": "Tank", "TANK": "Tank"}


@pytest.fixture()
def drom_parts(db_session):
    db_session.add_all([
        Part(vin="4T1B11HK3KU123456", brand="Toyota", model="Camry XV70",
             year=2019, category="engine", sub_category="lubrication",
             part_number="04152-YZZA6", part_name="Oil Filter", oem="true",
             price=900, stock=4),
        Part(vin=None, brand="Toyota", model="CAMRY", year=2018,
             category="БУ", sub_category="Перед.", part_number="20900",
             part_name="Бампер", oem="52119-33A10", price=5000, stock=1),
        Part(vin=None, brand="LEXUS", model="LX570", year=2015,
             category="БУ", sub_category=None, part_number="20866",
             part_name="Решетка радиатора", oem="PZ327-60098",
             price=38800, stock=1),
        Part(vin=None, brand="LEXUS", model="LX570", year=2015,
             category="БУ", sub_category="Задн.", part_number="20870",
             part_name="Бампер", oem="52159-60A10, 52159-60A20",
             price=7000, stock=1),
    ])
    db_session.commit()
    return db_session


def numbers(result):
    return sorted(p["part_number"] for p in result.parts)


def test_russian_part_name_and_brand(drom_parts):
    result = search_parts(drom_parts, "Есть решетку радиатора на лексус?")
    assert numbers(result) == ["20866"]


def test_search_by_oem_number(drom_parts):
    result = search_parts(drom_parts, "52159-60A20 есть?")
    assert numbers(result) == ["20870"]


def test_position_from_sub_category(drom_parts):
    result = search_parts(drom_parts, "задний бампер")
    assert numbers(result) == ["20870"]


def test_old_parts_still_found_with_same_model_in_drom(drom_parts):
    # «CAMRY» из Drom не должен скрыть «Camry XV70».
    result = search_parts(drom_parts, "масляный фильтр для Toyota Camry")
    assert numbers(result) == ["04152-YZZA6"]
