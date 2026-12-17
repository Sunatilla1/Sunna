from urllib.parse import quote

import requests


VPIC_BASE = "https://vpic.nhtsa.dot.gov/api/vehicles"
NHTSA_BASE = "https://api.nhtsa.gov"


def nhtsa_request(
    url: str,
    params: dict | None = None,
    timeout: int = 15,
) -> dict:
    try:
        response = requests.get(
            url,
            params=params,
            timeout=timeout,
        )
    except requests.exceptions.Timeout as exc:
        raise RuntimeError(
            "Превышено время ожидания ответа NHTSA"
        ) from exc
    except requests.exceptions.RequestException as exc:
        raise RuntimeError(
            "Не удалось соединиться с NHTSA"
        ) from exc

    if not response.ok:
        raise RuntimeError(
            f"NHTSA вернул HTTP-статус {response.status_code}"
        )

    try:
        data = response.json()
    except ValueError as exc:
        raise RuntimeError(
            "NHTSA вернул некорректный JSON"
        ) from exc

    if not isinstance(data, dict):
        raise RuntimeError(
            "Неожиданный формат ответа NHTSA"
        )

    return data


def decode_vin(
    vin: str,
    model_year: int | None = None,
) -> dict:
    vin = vin.upper().strip()
    params = {"format": "json"}

    if model_year is not None:
        params["modelyear"] = model_year

    data = nhtsa_request(
        f"{VPIC_BASE}/DecodeVinValues/{quote(vin, safe='')}",
        params,
    )
    results = data.get("Results")

    if (
        not isinstance(results, list)
        or not results
        or not isinstance(results[0], dict)
    ):
        raise RuntimeError(
            "NHTSA не вернул запись расшифровки VIN"
        )

    return results[0]


def get_recalls(
    make: str,
    model: str,
    year: int,
) -> list:
    data = nhtsa_request(
        f"{NHTSA_BASE}/recalls/recallsByVehicle",
        {
            "make": make,
            "model": model,
            "modelYear": year,
        },
    )
    results = data.get("results", [])

    if not isinstance(results, list):
        raise RuntimeError(
            "Неожиданный формат списка отзывных кампаний"
        )

    return results


def get_complaints(
    make: str,
    model: str,
    year: int,
) -> list:
    data = nhtsa_request(
        f"{NHTSA_BASE}/complaints/complaintsByVehicle",
        {
            "make": make,
            "model": model,
            "modelYear": year,
        },
    )
    results = data.get("results", [])

    if not isinstance(results, list):
        raise RuntimeError(
            "Неожиданный формат списка жалоб"
        )

    return results


def get_safety_ratings(
    make: str,
    model: str,
    year: int,
) -> list:
    make_path = quote(make, safe="")
    model_path = quote(model, safe="")

    data = nhtsa_request(
        f"{NHTSA_BASE}/SafetyRatings/modelyear/{year}"
        f"/make/{make_path}/model/{model_path}"
    )
    variants = data.get("Results", [])

    if not isinstance(variants, list):
        raise RuntimeError(
            "Неожиданный формат вариантов автомобиля"
        )

    ratings = []

    for variant in variants:
        if not isinstance(variant, dict):
            continue

        vehicle_id = variant.get("VehicleId")
        if vehicle_id is None:
            continue

        details = nhtsa_request(
            f"{NHTSA_BASE}/SafetyRatings/VehicleId/"
            f"{quote(str(vehicle_id), safe='')}"
        )
        results = details.get("Results", [])

        if isinstance(results, list) and results:
            ratings.append(results[0])

    return ratings