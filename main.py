import csv
import json
import logging
import os
import re
import time
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv
from fastapi import (
    Depends,
    FastAPI,
    HTTPException,
    Request,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from perplexity import Perplexity
from sqlalchemy import func
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

# Конфигурация.
BASE_DIR = Path(__file__).resolve().parent
ENV_PATH = BASE_DIR / ".env"
CSV_PATH = BASE_DIR / "vin_parts.csv"

load_dotenv(ENV_PATH)

PERPLEXITY_API_KEY = os.getenv(
    "PERPLEXITY_API_KEY", ""
).strip()

# Claude (Anthropic API). Если ключ задан — используем его вместо Perplexity.
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "").strip()
ANTHROPIC_MODEL = os.getenv(
    "ANTHROPIC_MODEL", "claude-opus-5-5"
).strip()

PERPLEXITY_MODEL = os.getenv(
    "PERPLEXITY_MODEL", "openai/gpt-6-luna"
).strip()

logger = logging.getLogger("uvicorn.error")

# Модули существующего проекта.
from src import autodev, nhtsa
from src.database.db import init_db
from src.database.deps import get_db
from src.database.models.admin_log import AdminLog
from src.database.models.part import Part
from src.assistant.retrieval import search_parts
from src.assistant import smalltalk
from src.assistant.answer import (
    SYSTEM_PROMPT,
    build_context,
    list_reply,
    not_found_reply,
    not_understood_reply,
    reply_is_grounded,
)

from src.auth.routes import router as auth_router
from src.cart.cart_routes import router as cart_router
from src.orders.order_routes import router as orders_router
from src.reviews.review_routes import router as reviews_router
from src.admin.admin_routes import router as admin_router

app = FastAPI(title="CarParts AI")
init_db()

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth_router, prefix="/auth")
app.include_router(cart_router)
app.include_router(orders_router, prefix="/orders")
app.include_router(reviews_router)
app.include_router(admin_router)

@app.middleware("http")
async def log_request_time(request: Request, call_next):
    start = time.perf_counter()
    response = await call_next(request)

    logger.info(
        "Request took %.3f seconds | %s",
        time.perf_counter() - start,
        request.url.path,
    )
    return response

@app.exception_handler(json.JSONDecodeError)
async def json_decode_error_handler(request: Request, exc):
    return JSONResponse(
        status_code=400,
        content={"detail": "Некорректный JSON"},
    )

@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc):
    return JSONResponse(
        status_code=422,
        content=jsonable_encoder({"detail": exc.errors()}),
    )

async def read_json_object(request: Request) -> dict:
    data = await request.json()

    if not isinstance(data, dict):
        raise HTTPException(
            status_code=400,
            detail="Тело запроса должно быть JSON-объектом",
        )

    return data

# -------------------- CSV-каталог --------------------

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

def validate_vin(vin: str) -> str:
    vin = vin.strip().upper()

    if not re.fullmatch(r"[A-HJ-NPR-Z0-9]{17}", vin):
        raise HTTPException(
            status_code=400,
            detail=(
                "VIN должен содержать 17 латинских букв "
                "и цифр, без I, O и Q"
            ),
        )

    return vin

def load_csv_parts() -> list[dict]:
    if not CSV_PATH.is_file():
        raise RuntimeError(
            "Файл vin_parts.csv не найден рядом с main.py"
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

                line = reader.line_num

                if None in row:
                    raise RuntimeError(
                        f"Лишние значения в строке CSV {line}"
                    )

                if any(
                    row.get(name) is None
                    for name in REQUIRED_COLUMNS
                ):
                    raise RuntimeError(
                        f"Неполная строка CSV {line}"
                    )

                vin = row["vin"].strip().upper()
                number = row["part_number"].strip()

                if not re.fullmatch(
                    r"[A-HJ-NPR-Z0-9]{17}",
                    vin,
                ):
                    raise RuntimeError(
                        f"Некорректный VIN в строке CSV {line}"
                    )

                if not number:
                    raise RuntimeError(
                        f"Нет номера детали в строке CSV {line}"
                    )

                year_text = row["year"].strip()

                try:
                    year = (
                        int(year_text)
                        if year_text
                        else None
                    )
                except ValueError as exc:
                    raise RuntimeError(
                        f"Некорректный год в строке CSV {line}"
                    ) from exc

                oem_text = row["oem"].strip().lower()

                if oem_text not in {
                    "true", "false", "1", "0", "yes", "no", ""
                }:
                    raise RuntimeError(
                        f"Некорректное поле oem в строке CSV {line}"
                    )

                # Цена и остаток — необязательные колонки,
                # нужны магазину и ассистенту.
                price = None
                price_text = (row.get("price") or "").strip()
                if price_text:
                    try:
                        price = float(price_text)
                    except ValueError as exc:
                        raise RuntimeError(
                            f"Некорректная цена в строке CSV {line}"
                        ) from exc

                stock = None
                stock_text = (row.get("stock") or "").strip()
                if stock_text:
                    try:
                        stock = int(stock_text)
                    except ValueError as exc:
                        raise RuntimeError(
                            f"Некорректный остаток в строке CSV {line}"
                        ) from exc

                parts.append(
                    {
                        "vin": vin,
                        "brand": row["brand"].strip(),
                        "model": row["model"].strip(),
                        "year": year,
                        "engine": row["engine"].strip() or None,
                        "category": row["category"].strip(),
                        "sub_category": row["sub_category"].strip(),
                        "part_number": number,
                        "part_name": row["part_name"].strip(),
                        "oem": oem_text in {"true", "1", "yes"},
                        "price": price,
                        "stock": stock,
                    }
                )

    except (OSError, UnicodeError, csv.Error) as exc:
        raise RuntimeError(
            "Не удалось прочитать vin_parts.csv"
        ) from exc

    return parts

def csv_parts_or_error() -> list[dict]:
    try:
        return load_csv_parts()
    except RuntimeError as exc:
        raise HTTPException(
            status_code=500,
            detail=str(exc),
        ) from exc

def vehicle_from_parts(
    vin: str,
    parts: list[dict],
) -> dict | None:
    matching = [
        part
        for part in parts
        if part["vin"] == vin
    ]

    if not matching:
        return None

    first = matching[0]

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
        "parts": matching,
        "source": "csv",
        "raw": {
            "brand": first["brand"],
            "model": first["model"],
            "year": first["year"],
            "engine": first["engine"],
        },
    }

@app.get("/api/vin/{vin}")
def decode_vin(vin: str):
    vin = validate_vin(vin)
    vehicle = vehicle_from_parts(
        vin,
        csv_parts_or_error(),
    )

    if vehicle is None and autodev.get_api_key():
        # VIN нет в vin_parts.csv: пробуем расшифровать его через auto.dev.
        # Деталей в этом случае нет (parts = []), ассистент их не придумывает.
        try:
            vehicle = autodev.decode_vin(vin)
        except RuntimeError as exc:
            logger.warning("auto.dev недоступен: %s", exc)

    if vehicle is None:
        raise HTTPException(
            status_code=404,
            detail="VIN отсутствует в vin_parts.csv",
        )

    return vehicle

def catalog_part(part: Part) -> dict:
    """Деталь из базы в том же виде, что раньше отдавал CSV."""
    oem = part.oem
    if isinstance(oem, str) and oem.strip().lower() in {
        "true", "false", "1", "0", "yes", "no", ""
    }:
        oem = oem.strip().lower() in {"true", "1", "yes"}

    return {
        "id": part.id,
        "vin": part.vin,
        "brand": part.brand or "",
        "model": part.model or "",
        "year": part.year,
        "engine": part.engine,
        "category": part.category or "",
        "sub_category": part.sub_category or "",
        "part_number": part.part_number or "",
        "part_name": part.part_name or "",
        "oem": oem,
        "price": part.price,
        "stock": part.stock,
    }


# Каталог берёт детали из таблицы parts (туда же импортируются
# vin_parts.csv и выгрузки Drom), чтобы сайт и ассистент видели
# одни и те же данные.
@app.get("/api/catalog")
def api_catalog(
    vin: str | None = None,
    brand: str | None = None,
    model: str | None = None,
    category: str | None = None,
    search: str | None = None,
    db: Session = Depends(get_db),
):
    query = db.query(Part)

    if vin and vin.strip():
        query = query.filter(Part.vin == validate_vin(vin))

    parts = [catalog_part(p) for p in query.order_by(Part.id).all()]

    filters = {
        "brand": brand,
        "model": model,
        "category": category,
    }

    for field, selected_value in filters.items():
        if selected_value and selected_value.strip():
            expected = selected_value.strip().casefold()
            parts = [
                part
                for part in parts
                if part[field].casefold() == expected
            ]

    if search and search.strip():
        q = search.strip().casefold()
        parts = [
            part
            for part in parts
            if q in part["part_name"].casefold()
            or q in part["part_number"].casefold()
        ]

    return parts

def find_csv_part(
    part_number: str,
    vin: str | None = None,
) -> dict | None:
    parts = csv_parts_or_error()
    number = part_number.strip().upper()

    normalized_vin = (
        validate_vin(vin)
        if vin and vin.strip()
        else None
    )

    return next(
        (
            part
            for part in parts
            if part["part_number"].upper() == number
            and (
                normalized_vin is None
                or part["vin"] == normalized_vin
            )
        ),
        None,
    )

@app.get("/api/catalog/{part_number}")
def api_catalog_item(
    part_number: str,
    vin: str | None = None,
    db: Session = Depends(get_db),
):
    query = db.query(Part).filter(
        func.upper(Part.part_number) == part_number.strip().upper()
    )
    if vin and vin.strip():
        query = query.filter(Part.vin == validate_vin(vin))

    part = query.order_by(Part.id).first()

    if part is None:
        raise HTTPException(
            status_code=404,
            detail="Деталь отсутствует в каталоге",
        )

    return catalog_part(part)

@app.get("/api/product/by-part/{part_number}")
def get_product_by_part(
    part_number: str,
    vin: str | None = None,
    db: Session = Depends(get_db),
):
    number = part_number.strip().upper()

    normalized_vin = (
        validate_vin(vin)
        if vin and vin.strip()
        else None
    )

    # Сначала ищем в базе — там цена, остаток и настоящий ID
    # для корзины.
    query = db.query(Part).filter(
        Part.part_number.ilike(number)
    )

    if normalized_vin:
        query = query.filter(Part.vin == normalized_vin)

    db_part = query.first()

    if db_part is not None:
        return {
            "source": "part",
            "id": db_part.id,
            "vin": db_part.vin,
            "brand": db_part.brand,
            "model": db_part.model,
            "year": db_part.year,
            "engine": db_part.engine,
            "category": db_part.category,
            "sub_category": db_part.sub_category,
            "part_number": db_part.part_number,
            "part_name": db_part.part_name,
            "oem": db_part.oem,
            "price": db_part.price,
            "stock": db_part.stock,
        }

    # Если в базе нет — отдаём данные из CSV.
    part = find_csv_part(part_number, vin)

    if part is None:
        raise HTTPException(
            status_code=404,
            detail="Деталь не найдена",
        )

    return {
        "source": "csv",
        **part,
        "id": None,
    }

# -------------------- Perplexity --------------------

def call_claude(messages: list) -> dict:
    """Ответ модели Claude только по переданным записям, без инструментов."""
    import anthropic

    system_text = "\n\n".join(
        item["content"] for item in messages if item["role"] == "system"
    )
    chat = [
        {"role": item["role"], "content": item["content"]}
        for item in messages
        if item["role"] != "system"
    ]

    try:
        client = anthropic.Anthropic(
            api_key=ANTHROPIC_API_KEY,
            timeout=60.0,
            max_retries=1,
        )
        response = client.beta.messages.create(
            model=ANTHROPIC_MODEL,
            max_tokens=2000,
            system=system_text,
            messages=chat,
            # Короткий ответ консультанта: низкий уровень рассуждений.
            output_config={"effort": "low"},
            # При отказе модели API сам повторит запрос на запасной модели.
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        )
    except anthropic.AuthenticationError:
        return {"error": "Claude отклонил ключ. Проверьте ANTHROPIC_API_KEY."}
    except anthropic.PermissionDeniedError:
        return {"error": "Нет доступа к Claude API (проверьте кредиты в console.anthropic.com)."}
    except anthropic.RateLimitError:
        return {"error": "Достигнут лимит запросов Claude API."}
    except anthropic.APIStatusError as exc:
        logger.error("Claude failed: HTTP %s %s", exc.status_code, exc.message)
        return {"error": f"Ошибка Claude API, HTTP {exc.status_code}."}
    except anthropic.APIConnectionError:
        return {"error": "Нет соединения с Claude API."}

    if response.stop_reason == "refusal":
        return {"error": "Claude отказался отвечать на запрос."}

    reply = "".join(
        block.text for block in response.content if block.type == "text"
    ).strip()

    if not reply:
        return {"error": "Claude вернул пустой ответ"}

    return {"reply": reply}


def call_llm(messages: list) -> dict:
    """Claude, если задан ANTHROPIC_API_KEY, иначе Perplexity."""
    if ANTHROPIC_API_KEY:
        return call_claude(messages)
    return call_perplexity(messages)


def call_perplexity(messages: list) -> dict:
    if not PERPLEXITY_API_KEY:
        return {
            "error": (
                "PERPLEXITY_API_KEY не задан. "
                "Добавьте ключ в .env рядом с main.py "
                "и перезапустите backend."
            )
        }

    system_text = "\n\n".join(
        item["content"]
        for item in messages
        if item["role"] == "system"
    )

    try:
        with Perplexity(
            api_key=PERPLEXITY_API_KEY,
            timeout=60.0,
            max_retries=1,
        ) as client:
            user_input = [
                {
                    "type": "message",
                    "role": item["role"],
                    "content": item["content"],
                }
                for item in messages
                if item["role"] != "system"
            ]
            try:
                # Без пресета и без tools: веб-поиск выключен,
                # модель видит только переданные записи из базы.
                response = client.responses.create(
                    model=PERPLEXITY_MODEL,
                    instructions=system_text,
                    max_steps=1,
                    input=user_input,
                )
            except Exception as exc:
                status = getattr(exc, "status_code", None)
                if status not in (400, 403, 404):
                    raise
                logger.warning(
                    "Model %s unavailable (HTTP %s), using preset fast "
                    "without web search",
                    PERPLEXITY_MODEL,
                    status,
                )
                # Запасной вариант: прежний пресет, но наш промпт
                # вместо пресетного и запрет вызывать инструменты
                # (веб-поиск).
                response = client.responses.create(
                    preset="fast",
                    instructions=system_text,
                    tool_choice="none",
                    max_steps=1,
                    input=user_input,
                )
        reply = response.output_text

        if not isinstance(reply, str) or not reply.strip():
            return {"error": "Perplexity вернул пустой ответ"}

        return {"reply": reply.strip()}

    except Exception as exc:
        status = getattr(exc, "status_code", None)

        logger.error(
            "Perplexity failed: %s, status=%s",
            type(exc).__name__,
            status,
        )

        if status == 401:
            error = (
                "Perplexity отклонил авторизацию. "
                "Проверьте PERPLEXITY_API_KEY."
            )
        elif status == 403:
            error = "Нет доступа к API Perplexity."
        elif status == 429:
            error = (
                "Достигнуты ограничения Perplexity. "
                "Проверьте лимиты и состояние API-аккаунта."
            )
        else:
            error = (
                "Не удалось получить ответ Perplexity. "
                f"Тип ошибки: {type(exc).__name__}."
            )
        if status is not None:
            error += f" HTTP-статус: {status}."

        return {"error": error}

def process_chat(user_message: str, db: Session) -> dict:
    manager_triggers = [
        "менеджер",
        "оператор",
        "живой человек",
    ]

    if any(
        trigger in user_message.lower()
        for trigger in manager_triggers
    ):
        return {
            "reply": "Ваш менеджер свяжется с вами в ближайшее время"
        }

    # 0. Приветствие, «спасибо», «пока» — отвечаем по-человечески.
    talk = smalltalk.detect(user_message)
    if talk.any and not talk.rest:
        return {
            "reply": smalltalk.smalltalk_reply(talk),
            "source": "smalltalk",
            "parts": [],
        }
    prefix = smalltalk.greeting_prefix(talk)
    if talk.any:
        user_message = talk.rest

    # 1. Сначала ищем в базе данных.
    result = search_parts(db, user_message)

    if not result.understood:
        return {
            "reply": prefix + not_understood_reply(),
            "source": "none",
            "parts": [],
        }

    # 2. Ничего не нашли — честно говорим, модель не вызываем.
    if not result.parts:
        return {
            "reply": prefix + not_found_reply(result),
            "source": "database",
            "parts": [],
        }

    # 3. Нашли — модель отвечает только по найденным записям.
    llm = call_llm(
        [
            {
                "role": "system",
                "content": SYSTEM_PROMPT + "\n" + build_context(result),
            },
            {"role": "user", "content": user_message},
        ]
    )

    reply = llm.get("reply")

    if "error" in llm:
        logger.warning("Assistant fallback to list: %s", llm["error"])
        reply = list_reply(result)
    elif not reply_is_grounded(reply, result):
        # Модель назвала артикул или цифру, которых нет в базе.
        logger.warning("Assistant reply not grounded, using list")
        reply = list_reply(result)

    return {
        "reply": prefix + reply,
        "source": "database",
        "parts": result.parts,
    }

@app.post("/chat")
async def chat(
    request: Request,
    db: Session = Depends(get_db),
):
    data = await read_json_object(request)
    message = data.get("message")

    if not isinstance(message, str) or not message.strip():
        raise HTTPException(
            status_code=400,
            detail="Поле 'message' должно содержать непустую строку",
        )

    return await run_in_threadpool(
        process_chat,
        message.strip(),
        db,
    )

# -------------------- Запрос менеджера --------------------


admin_ws_connections: set[WebSocket] = set()

@app.websocket("/ws/admin/manager-requests")
async def ws_manager_requests(websocket: WebSocket):
    await websocket.accept()
    admin_ws_connections.add(websocket)

    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        pass
    finally:
        admin_ws_connections.discard(websocket)

async def notify_admins_manager_request(user_info: dict):
    disconnected = []

    for websocket in list(admin_ws_connections):
        try:
            await websocket.send_json(
                {
                    "type": "manager_request",
                    "user": user_info,
                    "created_at": datetime.utcnow().isoformat(),
                }
            )
        except Exception:
            disconnected.append(websocket)

    for websocket in disconnected:
        admin_ws_connections.discard(websocket)

@app.post("/assistant/request-manager")
async def request_manager(
    request: Request,
    db: Session = Depends(get_db),
):
    data = await read_json_object(request)

    user_info = {
        "id": data.get("user_id"),
        "name": data.get("name"),
        "email": data.get("email"),
        "phone": data.get("phone"),
    }

    log = AdminLog(
        action="REQUEST_MANAGER",
        product_id=None,
        before=None,
        after=json.dumps(user_info, ensure_ascii=False),
        created_at=datetime.utcnow(),
    )

    db.add(log)
    db.commit()

    await notify_admins_manager_request(user_info)

    return {
        "reply": "Ваш менеджер свяжется с вами в ближайшее время"
    }

@app.get("/admin/manager-requests")
def get_manager_requests(db: Session = Depends(get_db)):
    logs = (
        db.query(AdminLog)
        .filter(AdminLog.action == "REQUEST_MANAGER")
        .all()
    )

    result = []

    for log in logs:
        try:
            data = json.loads(log.after) if log.after else {}
        except (json.JSONDecodeError, TypeError):
            data = {}

        if not isinstance(data, dict):
            data = {}

        result.append(
            {
                "id": log.id,
                "user_name": data.get("name"),
                "user_email": data.get("email"),
                "user_phone": data.get("phone"),
                "created_at": (
                    log.created_at.isoformat()
                    if log.created_at
                    else None
                ),
            }
        )

    return result

@app.delete("/admin/manager-requests/{log_id}")
def delete_manager_request(
    log_id: int,
    db: Session = Depends(get_db),
):
    log = (
        db.query(AdminLog)
        .filter(AdminLog.id == log_id)
        .first()
    )

    if log is None:
        raise HTTPException(
            status_code=404,
            detail="Запрос не найден",
        )

    db.delete(log)
    db.commit()

    return {"status": "ok"}

# -------------------- Дополнительные NHTSA-маршруты --------------------

# Основные VIN-поиск и каталог не используют эти маршруты.
@app.get("/api/nhtsa/vin/{vin}")
def nhtsa_vin(vin: str):
    vin = validate_vin(vin)

    try:
        return nhtsa.decode_vin(vin)
    except RuntimeError as exc:
        raise HTTPException(
            status_code=502,
            detail=str(exc),
        ) from exc

@app.get("/api/nhtsa/recalls")
def nhtsa_recalls(make: str, model: str, year: int):
    try:
        return nhtsa.get_recalls(make, model, year)
    except RuntimeError as exc:
        raise HTTPException(
            status_code=502,
            detail=str(exc),
        ) from exc

@app.get("/api/nhtsa/complaints")
def nhtsa_complaints(make: str, model: str, year: int):
    try:
        return nhtsa.get_complaints(make, model, year)
    except RuntimeError as exc:
        raise HTTPException(
            status_code=502,
            detail=str(exc),
        ) from exc

@app.get("/")
def root():
    return {
        "message": "CarParts AI backend работает!",
        "catalog_source": "vin_parts.csv",
        "csv_exists": CSV_PATH.is_file(),
    }
