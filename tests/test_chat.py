# test_chat.py
# Ассистент должен отвечать только по данным из базы.
import pytest

import main
from src.database.deps import get_db
from src.database.models.part import Part


def add_parts(client):
    db = next(client.app.dependency_overrides[get_db]())
    db.add_all(
        [
            Part(
                vin="4T1B11HK3KU123456", brand="Toyota",
                model="Camry XV70", year=2019, engine="2.5",
                category="engine", sub_category="lubrication",
                part_number="04152-YZZA6", part_name="Oil Filter",
                oem="true", price=900, stock=4,
            ),
            Part(
                vin="4T1B11HK3KU123456", brand="Toyota",
                model="Camry XV70", year=2019, engine="2.5",
                category="brakes_front", sub_category="pads",
                part_number="04465-33480", part_name="Front Brake Pads",
                oem="true", price=3500, stock=0,
            ),
        ]
    )
    db.commit()


class Calls(list):
    fake = None


@pytest.fixture()
def llm_calls(monkeypatch):
    """Подменяем модель и запоминаем, что ей передали."""
    calls = Calls()

    def fake(messages):
        calls.append(messages)
        return {"reply": fake.reply}

    fake.reply = "Ответ модели"
    monkeypatch.setattr(main, "call_llm", fake)
    calls.fake = fake
    return calls


# 1) ПУСТОЕ СООБЩЕНИЕ
def test_chat_empty_message(client):
    response = client.post("/chat", json={"message": ""})
    assert response.status_code == 400


# 2) ТРИГГЕР НА МЕНЕДЖЕРА
@pytest.mark.parametrize("text", [
    "Позвать менеджера",
    "Мне нужен менеджер",
    "Хочу поговорить с менеджером",
    "оператор",
    "живой человек",
])
def test_chat_manager_trigger(client, text):
    response = client.post("/chat", json={"message": text})
    assert response.status_code == 200
    assert response.json()["reply"] == "Ваш менеджер свяжется с вами в ближайшее время"


# 3) ДЕТАЛЬ ЕСТЬ В БАЗЕ — модель получает только найденные записи
def test_chat_found_part_passes_db_records(client, llm_calls):
    add_parts(client)
    llm_calls.fake.reply = (
        "Есть Oil Filter, арт. 04152-YZZA6 для Toyota Camry XV70, "
        "цена 900, в наличии 4 шт."
    )

    response = client.post(
        "/chat", json={"message": "Есть масляный фильтр на Тойоту Камри?"}
    )
    data = response.json()

    assert response.status_code == 200
    assert data["reply"] == llm_calls.fake.reply
    assert [p["part_number"] for p in data["parts"]] == ["04152-YZZA6"]

    system = llm_calls[0][0]["content"]
    assert "04152-YZZA6" in system
    assert "04465-33480" not in system  # колодки не просили


# 4) ДЕТАЛИ НЕТ — честный ответ, модель не вызывается
@pytest.mark.parametrize("text, expected", [
    ("Есть деталь 99999-XX111?", "Детали с артикулом 99999-XX111 нет в нашей базе"),
    ("турбина для Камри", "«турбина»"),
    ("свечи зажигания для лады", "Запчастей для Lada в нашей базе нет"),
    ("колодки VIN 1HGCM82633A004352", "VIN 1HGCM82633A004352 нет в нашей базе"),
])
def test_chat_missing_part_no_llm(client, llm_calls, text, expected):
    add_parts(client)

    response = client.post("/chat", json={"message": text})
    data = response.json()

    assert response.status_code == 200
    assert expected in data["reply"]
    assert data["parts"] == []
    assert llm_calls == []


# 5) МОДЕЛЬ ВЫДУМАЛА ЦЕНУ — отдаём записи из базы
def test_chat_ungrounded_reply_replaced(client, llm_calls):
    add_parts(client)
    llm_calls.fake.reply = "Масляный фильтр стоит 450 рублей, есть 10 шт."

    response = client.post(
        "/chat", json={"message": "масляный фильтр камри"}
    )
    reply = response.json()["reply"]

    assert "450" not in reply
    assert "04152-YZZA6" in reply
    assert "цена 900" in reply


# 6) ОШИБКА API — тоже отдаём записи из базы
def test_chat_llm_error_falls_back_to_list(client, monkeypatch):
    add_parts(client)
    monkeypatch.setattr(
        main, "call_llm", lambda messages: {"error": "нет ключа"}
    )

    response = client.post("/chat", json={"message": "передние колодки камри"})
    reply = response.json()["reply"]

    assert "04465-33480" in reply
    assert "нет в наличии" in reply


# 7) ОБЫЧНОЕ СООБЩЕНИЕ без детали — подсказка, модель не вызывается
@pytest.mark.parametrize("text, expected", [
    ("Привет", "Здравствуйте"),
    ("Добрый день!", "Здравствуйте"),
    ("Здравствуйте, как дела?", "всё отлично"),
    ("спасибо", "Пожалуйста"),
    ("Спасибо, пока", "Всего доброго"),
    ("кто ты?", "ассистент магазина"),
])
def test_chat_greeting(client, llm_calls, text, expected):
    response = client.post("/chat", json={"message": text})
    assert response.status_code == 200
    assert expected in response.json()["reply"]
    assert response.json()["parts"] == []
    assert llm_calls == []


def test_chat_greeting_with_question(client, llm_calls):
    add_parts(client)
    response = client.post(
        "/chat", json={"message": "Привет! Колодки для Lada Granta"}
    )
    reply = response.json()["reply"]
    assert reply.startswith("Здравствуйте!")
    assert "нет" in reply


# 8) ОПЕЧАТКИ — бот всё равно находит деталь в базе
@pytest.mark.parametrize("text, number", [
    ("филтр масляный тайота камрий", "04152-YZZA6"),
    ("калодки на камри", "04465-33480"),
])
def test_chat_typos(client, llm_calls, text, number):
    add_parts(client)
    response = client.post("/chat", json={"message": text})
    assert number in [p["part_number"] for p in response.json()["parts"]]
