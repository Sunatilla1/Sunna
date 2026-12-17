"""Расшифровка VIN через API auto.dev (https://docs.auto.dev/v2/products/vin-decode).

Ключ берётся только из переменной окружения AUTO_DEV_API_KEY (.env).
"""

import os
from urllib.parse import quote

import requests


AUTO_DEV_BASE = "https://api.auto.dev"


def get_api_key() -> str:
    return os.getenv("AUTO_DEV_API_KEY", "").strip()


def decode_vin(vin: str, timeout: int = 10) -> dict | None:
    """Возвращает данные автомобиля или None, если auto.dev не знает VIN.

    RuntimeError — если ключа нет или сервис недоступен.
    """
    api_key = get_api_key()
    if not api_key:
        raise RuntimeError("Ключ AUTO_DEV_API_KEY не задан")

    vin = vin.upper().strip()

    try:
        response = requests.get(
            f"{AUTO_DEV_BASE}/vin/{quote(vin, safe='')}",
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=timeout,
        )
    except requests.exceptions.Timeout as exc:
        raise RuntimeError(
            "Превышено время ожидания ответа auto.dev"
        ) from exc
    except requests.exceptions.RequestException as exc:
        raise RuntimeError(
            "Не удалось соединиться с auto.dev"
        ) from exc

    if response.status_code in (400, 404):
        return None

    if response.status_code not in (200, 207):
        raise RuntimeError(
            f"auto.dev вернул HTTP-статус {response.status_code}"
        )

    try:
        data = response.json()
    except ValueError as exc:
        raise RuntimeError("auto.dev вернул некорректный JSON") from exc

    if not isinstance(data, dict):
        raise RuntimeError("Неожиданный формат ответа auto.dev")

    vehicle = data.get("vehicle") if isinstance(data.get("vehicle"), dict) else {}
    make = data.get("make") or vehicle.get("make")
    model = data.get("model") or vehicle.get("model")

    # 207: auto.dev не смог определить марку и модель.
    if not make and not model:
        return None

    return {
        "vin": vin,
        "make": make,
        "brand": make,
        "model": model,
        "year": vehicle.get("year") or data.get("year"),
        "engine": data.get("engine"),
        "trim": data.get("trim"),
        "fuel_type": data.get("fuel"),
        "drive_type": data.get("drive"),
        "body_class": data.get("body"),
        "fuel": data.get("fuel"),
        "drive": data.get("drive"),
        "body": data.get("body"),
        "transmission": data.get("transmission"),
        "parts": [],
        "source": "auto.dev",
        "raw": data,
    }
