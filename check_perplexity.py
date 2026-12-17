"""Проверка доступа к Perplexity API. Ключ не печатается.

Запуск: python check_perplexity.py
"""
import os
from pathlib import Path

from dotenv import load_dotenv
from perplexity import Perplexity

load_dotenv(Path(__file__).resolve().parent / ".env")
key = os.getenv("PERPLEXITY_API_KEY", "").strip()
print("Ключ задан:", bool(key), "| длина:", len(key), "| начинается с pplx-:", key.startswith("pplx-"))

tests = {
    "preset fast (как было раньше)": dict(preset="fast"),
    "model openai/gpt-6-luna": dict(model="openai/gpt-6-luna"),
    "model perplexity/sonar": dict(model="perplexity/sonar"),
}

with Perplexity(api_key=key, timeout=60.0, max_retries=0) as client:
    for name, params in tests.items():
        try:
            r = client.responses.create(input="Скажи: ок", **params)
            print(f"[OK]   {name}: {r.output_text[:60]!r}")
        except Exception as exc:
            status = getattr(exc, "status_code", None)
            body = str(getattr(exc, "body", "") or exc)[:300]
            print(f"[FAIL] {name}: {type(exc).__name__} HTTP {status}: {body}")

    try:
        r = client.chat.completions.create(
            model="sonar",
            messages=[{"role": "user", "content": "Скажи: ок"}],
        )
        print("[OK]   chat.completions sonar:", r.choices[0].message.content[:60])
    except Exception as exc:
        status = getattr(exc, "status_code", None)
        body = str(getattr(exc, "body", "") or exc)[:300]
        print(f"[FAIL] chat.completions sonar: {type(exc).__name__} HTTP {status}: {body}")
