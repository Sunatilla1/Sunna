# Расшифровка VIN через auto.dev, когда VIN нет в vin_parts.csv.
import requests

CSV_VIN = "WP0AF2A99KS165242"      # есть в vin_parts.csv
UNKNOWN_VIN = "1HGCM82633A004352"  # нет в vin_parts.csv


class FakeResponse:
    def __init__(self, status_code, data=None):
        self.status_code = status_code
        self._data = data or {}

    def json(self):
        return self._data


def fake_get_factory(response, calls):
    def fake_get(url, headers=None, timeout=None):
        calls.append((url, headers))
        if isinstance(response, Exception):
            raise response
        return response
    return fake_get


def test_unknown_vin_decoded_by_auto_dev(client, monkeypatch):
    monkeypatch.setenv("AUTO_DEV_API_KEY", "TESTKEY")
    calls = []
    monkeypatch.setattr(
        "src.autodev.requests.get",
        fake_get_factory(FakeResponse(200, {
            "vin": UNKNOWN_VIN,
            "make": "Honda",
            "model": "Accord",
            "engine": "3.0L V6",
            "trim": "EX",
            "body": "Coupe",
            "drive": "FWD",
            "fuel": "Gasoline",
            "vehicle": {"year": 2003, "make": "Honda", "model": "Accord"},
        }), calls),
    )

    response = client.get(f"/api/vin/{UNKNOWN_VIN}")

    assert response.status_code == 200
    data = response.json()
    assert data["source"] == "auto.dev"
    assert data["make"] == "Honda"
    assert data["model"] == "Accord"
    assert data["year"] == 2003
    assert data["engine"] == "3.0L V6"
    assert data["parts"] == []
    assert calls[0][0] == f"https://api.auto.dev/vin/{UNKNOWN_VIN}"
    assert calls[0][1]["Authorization"] == "Bearer TESTKEY"


def test_csv_vin_does_not_call_auto_dev(client, monkeypatch):
    monkeypatch.setenv("AUTO_DEV_API_KEY", "TESTKEY")
    calls = []
    monkeypatch.setattr(
        "src.autodev.requests.get",
        fake_get_factory(FakeResponse(500), calls),
    )

    response = client.get(f"/api/vin/{CSV_VIN}")

    assert response.status_code == 200
    assert response.json()["source"] == "csv"
    assert calls == []


def test_auto_dev_not_found_keeps_404(client, monkeypatch):
    monkeypatch.setenv("AUTO_DEV_API_KEY", "TESTKEY")
    monkeypatch.setattr(
        "src.autodev.requests.get",
        fake_get_factory(FakeResponse(404), []),
    )

    response = client.get(f"/api/vin/{UNKNOWN_VIN}")
    assert response.status_code == 404


def test_auto_dev_unavailable_keeps_404(client, monkeypatch):
    monkeypatch.setenv("AUTO_DEV_API_KEY", "TESTKEY")
    monkeypatch.setattr(
        "src.autodev.requests.get",
        fake_get_factory(requests.exceptions.ConnectionError(), []),
    )

    response = client.get(f"/api/vin/{UNKNOWN_VIN}")
    assert response.status_code == 404


def test_without_key_auto_dev_is_skipped(client, monkeypatch):
    calls = []
    monkeypatch.setattr(
        "src.autodev.requests.get",
        fake_get_factory(FakeResponse(500), calls),
    )

    response = client.get(f"/api/vin/{UNKNOWN_VIN}")
    assert response.status_code == 404
    assert calls == []
