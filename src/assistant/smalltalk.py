"""Приветствия, благодарности и прощания.

Отвечаем на них по-человечески, не обращаясь к базе и модели.
Если после приветствия есть вопрос про запчасти, отдаём его дальше
в поиск, а к ответу добавляем приветствие.
"""
import re
from dataclasses import dataclass

GREETINGS = [
    "добрый день", "добрый вечер", "доброе утро", "доброй ночи",
    "здравствуйте", "здравствуй", "здрасте", "здрасьте", "приветствую",
    "привет", "приветик", "салам", "салют", "хай", "хелло",
    "hello", "hi", "hey", "assalomu alaykum", "ассалому алейкум",
]
HOW_ARE_YOU = [
    "как дела", "как ты", "как вы", "как поживаете", "как жизнь",
    "как настроение", "что нового",
]
THANKS = [
    "большое спасибо", "спасибо", "спс", "благодарю", "мерси",
    "thanks", "thank you", "рахмат",
]
BYE = [
    "до свидания", "до встречи", "всего доброго", "всего хорошего",
    "пока", "bye", "goodbye",
]
WHO_ARE_YOU = [
    "кто ты", "кто вы", "ты кто", "вы кто", "что ты умеешь",
    "что вы умеете", "чем можешь помочь", "чем можете помочь",
]
FILLER = {"ну", "а", "и", "же", "у", "тебя", "вас", "там", "друг", "бот"}

HINT = (
    "Подскажу по нашему каталогу запчастей: напишите название детали, "
    "артикул, VIN или марку и модель автомобиля, например "
    "«масляный фильтр для Toyota Camry»."
)


@dataclass
class SmallTalk:
    greeting: bool = False
    how_are_you: bool = False
    thanks: bool = False
    bye: bool = False
    who: bool = False
    rest: str = ""

    @property
    def any(self) -> bool:
        return (
            self.greeting or self.how_are_you or self.thanks
            or self.bye or self.who
        )


def _strip(text: str, phrases: list[str]) -> tuple[str, bool]:
    found = False
    for phrase in sorted(phrases, key=len, reverse=True):
        pattern = r"(?<![\w])" + re.escape(phrase) + r"(?![\w])"
        text, n = re.subn(pattern, " ", text)
        found = found or n > 0
    return text, found


def detect(message: str) -> SmallTalk:
    text = message.lower().replace("ё", "е")
    result = SmallTalk()
    text, result.greeting = _strip(text, GREETINGS)
    text, result.how_are_you = _strip(text, HOW_ARE_YOU)
    text, result.thanks = _strip(text, THANKS)
    text, result.bye = _strip(text, BYE)
    text, result.who = _strip(text, WHO_ARE_YOU)
    words = [
        w for w in re.findall(r"[\w\-]+", text) if w not in FILLER
    ]
    result.rest = " ".join(words)
    return result


def greeting_prefix(talk: SmallTalk) -> str:
    return "Здравствуйте! " if talk.greeting else ""


def smalltalk_reply(talk: SmallTalk) -> str:
    """Ответ, когда в сообщении нет ничего, кроме вежливых слов."""
    if talk.bye:
        if talk.thanks:
            return "Пожалуйста! Рад был помочь. Всего доброго, обращайтесь!"
        return "Всего доброго! Если понадобятся запчасти, пишите."
    if talk.thanks:
        return (
            "Пожалуйста, рад помочь! Если нужно подобрать что-то ещё, "
            "просто напишите."
        )
    if talk.who:
        return (
            "Я ассистент магазина автозапчастей. Ищу детали в нашей базе "
            "и говорю, есть ли они в наличии и сколько стоят. " + HINT
        )
    if talk.how_are_you:
        prefix = "Здравствуйте! " if talk.greeting else ""
        return (
            prefix + "Спасибо, всё отлично! Чем могу помочь? " + HINT
        )
    return "Здравствуйте! Рад вас видеть. Чем могу помочь? " + HINT
