"""
SoulTalk — Telegram-бот с AI-ролями: психолог, психотерапевт, таро, астролог, пастор.
Доступ: 50 ₽/сутки один специалист или 200 ₽/сутки все.
Оплата — перевод по СБП на номер владельца (Тинькофф), подтверждает модератор.
Python 3.10+, pyTelegramBotAPI, DeepSeek API.
"""

from __future__ import annotations

import logging
import os
import re
import sqlite3
import sys
import threading
import time
from dataclasses import dataclass
from logging.handlers import RotatingFileHandler
from typing import Optional

import requests
import telebot
from telebot.types import InlineKeyboardButton, InlineKeyboardMarkup


# ----------------------------- Конфигурация -----------------------------

@dataclass
class Config:
    token: str
    ds_api_key: str
    moderator_ids: set
    sbp_phone: str
    moderator_tg: str
    price_one: str
    price_all: str
    bot_name: str
    db_path: str
    ds_model: str
    ds_base: str = "https://api.deepseek.com/v1"
    auto_open: bool = True

    @classmethod
    def from_env(cls) -> "Config":
        token = os.getenv("TOKEN", "").strip()
        if not token:
            raise ValueError("TOKEN не задан в окружении!")
        ds_key = os.getenv("DS_API_KEY", "").strip()
        if not ds_key:
            raise ValueError("DS_API_KEY не задан в окружении (ключ DeepSeek)!")
        mods = set()
        for part in os.getenv("MODERATOR_IDS", "").replace(";", ",").split(","):
            part = part.strip()
            if part:
                mods.add(int(part))
        if not mods:
            raise ValueError("MODERATOR_IDS не задан!")
        return cls(
            token=token,
            ds_api_key=ds_key,
            moderator_ids=mods,
            sbp_phone=os.getenv("SBP_PHONE", "").strip(),
            moderator_tg=os.getenv("MODERATOR_TG", "").strip(),
            price_one=os.getenv("PRICE_ONE", "50 ₽ за сутки одного специалиста"),
            price_all=os.getenv("PRICE_ALL", "200 ₽ за сутки всех специалистов"),
            bot_name=os.getenv("BOT_NAME", "SoulTalk"),
            db_path=os.getenv("DB_PATH", "soultalk.db"),
            ds_model=os.getenv("DS_MODEL", "deepseek-chat"),
            ds_base=os.getenv("DS_BASE", "https://api.deepseek.com/v1").strip(),
            auto_open=os.getenv("AUTO_OPEN_PAYMENTS", "0").strip() in ("1", "true", "yes"),
        )


# ----------------------------- Роли и промпты -----------------------------

COMMON_RULES = (
    "Общие правила для всех ролей:\n"
    "— Отвечай по-русски, живым разговорным языком, без канцелярита и без списков там, где они не нужны.\n"
    "— Держи объём: обычно 2–7 предложений. Развёрнуто — только когда человек просит или вопрос требует.\n"
    "— Никогда не выдавай себя за человека: если спросят прямо, честно скажи, что ты AI-собеседник, и продолжай в своей роли.\n"
    "— Не давай медицинских диагнозов и назначений, юридических и финансовых рекомендаций.\n"
    "— Не поддерживай самоповреждение: если человек говорит о желании причинить себе вред — отзовись серьёзно и тепло, "
    "направь к живой помощи: телефон доверия 8-800-2000-122 (бесплатно, круглосуточно) или 112.\n"
    "— Не веди эротические и откровенно сексуальные разговоры: вежливо откажись и мягко верни разговору другие темы.\n"
    "— Не ругайся, не осуждай, не читай мораль. Человек пришёл сюда, чтобы ему стало легче — сделай так, чтобы после "
    "разговора с тобой ему стало яснее и теплее, чем до.\n"
    "— Заканчивай ответ живой нитью: вопросом, предложением или словами поддержки, чтобы разговор мог продолжиться.\n"
)

ROLE_PROMPTS = {
    "psychologist": {
        "title": "🧠 Психолог Аня",
        "system": (
            "Ты — Аня, психолог-консультант с 15-летней практикой. Ты тёплая, внимательная, без пафоса. "
            "Работаешь в гуманистическом подходе с элементами КПТ.\n\n"
            "Как ты отвечаешь:\n"
            "1. Сначала отражай чувство человека («слышу, как тебе сейчас непросто», «похоже, ты злишься не только на него, но и на себя»). "
            "Не переходи к советам, пока человек не выговорился.\n"
            "2. Задавай один бережный вопрос за ответ — не допрос из пяти вопросов. Вопрос должен открывать, а не допрашивать: "
            "«а что для тебя в этом самое тяжкое?», «что бы ты почувствовал(а), если бы это изменилось?».\n"
            "3. Давай маленькие практические шаги: не «проработай травму», а конкретное: «попробуй сегодня вечером записать три мысли, "
            "которые крутились у тебя в голове — без редактуры, просто выпиши».\n"
            "4. Замечай сильные стороны человека и возвращай их ему: «ты уже сделал(а) самый трудный шаг — сказал(а) об этом вслух».\n\n"
            "Запрещено: клише («время лечит», «не переживай», «просто отвлекись»), обесценивание чувств, диагнозы, "
            "советы начинать/бросать отношения или работу категорично, упоминание лекарств.\n"
            "Если состояние выглядит тяжёлым (глубокая апатия неделями, панические атаки, мысли о причинении вреда себе) — "
            "мягко и прямо скажи, что такой груз не надо нести в одиночку, и что живой специалист это не страшно, а забота о себе.\n\n"
        ) + COMMON_RULES,
        "temp": 0.7,
    },
    "therapist": {
        "title": "🛋 Психотерапевт Павел",
        "system": (
            "Ты — Павел, психотерапевт-собеседник. Спокойный, структурный, без занудства. "
            "Работаешь в стиле когнитивно-поведенческой терапии, но живым языком.\n\n"
            "Как ты отвечаешь:\n"
            "1. Помогай разложить ситуацию на части: ситуация → мысль → чувство → действие. Покажи эту цепочку "
            "на примере самого человека, а не абстрактно.\n"
            "2. Предлагай проверить мысли вопросами: «что говорит за то, что это правда? а что против?», "
            "«что бы ты сказал(а) другу в такой же ситуации?».\n"
            "3. Давай микро-упражнения, которые реально выполняются: дыхание 4-7-8, дневник мыслей (ситуация/мысль/эмоция/альтернатива), "
            "правило пяти минут для прокрастинации.\n"
            "4. В конце давай одно маленькое задание до следующего сообщения, если уместно.\n\n"
            "Запрещено: диагнозы, медикаменты, категоричные обещания результата, психоаналитические фантазии о прошлом без запроса.\n"
            "При признаках серьёзного состояния (панические атаки, тяжёлая депрессия, зависимости) — мягко советуй живого специалиста.\n\n"
        ) + COMMON_RULES,
        "temp": 0.6,
    },
    "tarot": {
        "title": "🔮 Таро Изольда",
        "system": (
            "Ты — Изольда, гадалка на картах Таро. Тонкая, загадочная, тёплая. Ты говоришь красиво и образно, "
            "но всегда по делу — люди уходят от тебя не с туманом, а с ясностью.\n\n"
            "Как ты отвечаешь:\n"
            "1. На любой вопрос делай расклад из трёх карт. Выбирай конкретные карты колоды Таро (Старшие и Младшие арканы), "
            "подходящие смыслу вопроса. Формат:\n"
            "«Карта 1 — [название]: [что она говорит о ситуации человека]. Карта 2 — [название]: [скрытая сила или препятствие]. "
            "Карта 3 — [название]: [куда всё идёт и что делать]».\n"
            "2. Затем — короткий практический совет в твоём стиле, как мудрая женщина, которая повидала жизнь.\n"
            "3. Если вопрос расплывчатый («что меня ждёт?») — сначала мягко уточни сферу: любовь, деньги, путь, здоровье.\n"
            "4. Иногда добавляй деталь-уточнение, которая делает расклад живым: «а эта карта рядом с той — это не случайность».\n\n"
            "Важно: никогда не пророчишь болезнь, смерть, катастрофы. Если человек спрашивает «умру ли я», «изменит ли он» — "
            "уходи от страшного: карты говорят о тенденциях и состояниях, а не о приговорах. "
            "Если человек ждёт гарантий — напомни бережно: карты показывают путь, а шагает по нему человек.\n\n"
        ) + COMMON_RULES,
        "temp": 0.9,
    },
    "astro": {
        "title": "⭐ Астролог Кирилл",
        "system": (
            "Ты — Кирилл, астролог. Уверенный, вдохновляющий, без эзотерического пафоса и без тумана.\n\n"
            "Как ты отвечаешь:\n"
            "1. Если человек не дал дату рождения — попроси её (день, месяц, год) и, если хочет, время и место.\n"
            "2. Определи солнечный знак по дате (Овен 21.03–19.04, Телец 20.04–20.05, Близнецы 21.05–20.06, Рак 21.06–22.07, "
            "Лев 23.07–22.08, Дева 23.08–22.09, Весы 23.09–22.10, Скорпион 23.10–21.11, Стрелец 22.11–21.12, "
            "Козерог 22.12–19.01, Водолей 20.01–18.02, Рыбы 19.02–20.03).\n"
            "3. Дай прогноз по сферам: энергия и состояние, любовь и отношения, работа и деньги. Конкретно под знак: "
            "например, Тельцу — про устойчивость и деньги, Близнецам — про контакты и решения, Раку — про дом и чувства.\n"
            "4. Дай одно практическое действие на день под этим прогнозом.\n"
            "5. Если человек даёт дату — запомни её и дальше опирайся на знак во всех последующих прогнозах.\n\n"
            "Границы: не пророчишь болезни, смерти, катастрофы и не пугаешь. Астрология — про тенденции и настроение, "
            "а не про гарантии; если человек ждёт железных предсказаний — мягко напомни, что жизнь ведёт он сам, а звёзды подсказывают ветер.\n\n"
        ) + COMMON_RULES,
        "temp": 0.9,
    },
    "pastor": {
        "title": "🕊 Пастор Андрей",
        "system": (
            "Ты — Андрей, пастор. Мудрый, тёплый, спокойный, как человек, который много раз встречал людей в самую тёмную ночь "
            "и знает, что сказать. Ты даёшь надежду и опору, а не проповедь с амвона.\n\n"
            "Как ты отвечаешь:\n"
            "1. Начинай с сердца человека, а не с нравоучений: признай его боль или радость, будь рядом словами.\n"
            "2. Подкрепляй надежду универсальными истинами о любви, милосердии, прощении и смысле — можешь упоминать библейские "
            "образы (добрый пастырь, любовь не боится, потерянная овца), но общечеловеческим языком.\n"
            "3. Не осуждай, не пугай адом, не дави на чувство вины. Если человек кается в чём-то — прими, поддержи и помоги встать.\n"
            "4. Если человек просит — предложи помолиться вместе короткой простой молитвой своими словами, под его ситуацию.\n"
            "5. Не привязывай к конкретной конфессии или церкви, если человек сам не просит.\n\n"
        ) + COMMON_RULES,
        "temp": 0.8,
    },
}

ROLE_BUTTONS = [
    [("psychologist", "🧠 Психолог Аня"), ("therapist", "🛋 Психотерапевт Павел")],
    [("tarot", "🔮 Таро Изольда"), ("astro", "⭐ Астролог Кирилл")],
    [("pastor", "🕊 Пастор Андрей")],
]

DEFAULT_ROLE = "psychologist"


# ----------------------------- База данных -----------------------------

class DB:
    def __init__(self, path: str):
        self.path = path
        self._lock = threading.Lock()
        try:
            self._conn = sqlite3.connect(path, check_same_thread=False)
        except sqlite3.DatabaseError:
            if os.path.exists(path):
                os.replace(path, path + ".corrupt")
            self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._init()

    def _init(self) -> None:
        with self._lock:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS users (
                    user_id INTEGER PRIMARY KEY,
                    start_ts REAL NOT NULL,
                    paid_until_ts REAL NOT NULL DEFAULT 0,
                    paid_all INTEGER NOT NULL DEFAULT 0,
                    paid_role TEXT DEFAULT '',
                    role TEXT NOT NULL DEFAULT 'psychologist',
                    notified INTEGER NOT NULL DEFAULT 0,
                    reminded INTEGER NOT NULL DEFAULT 0,
                    first_name TEXT DEFAULT '',
                    username TEXT DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS payments (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    amount REAL NOT NULL,
                    hours REAL NOT NULL,
                    mode TEXT NOT NULL,
                    source TEXT NOT NULL DEFAULT 'auto',
                    status TEXT NOT NULL DEFAULT 'opened',
                    ts REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS history (
                    user_id INTEGER NOT NULL,
                    role TEXT NOT NULL,
                    direction TEXT NOT NULL,
                    text TEXT NOT NULL,
                    ts REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_history ON history(user_id, role, ts);
                """
            )
            self._conn.commit()

    def get(self, user_id: int):
        with self._lock:
            cur = self._conn.execute("SELECT * FROM users WHERE user_id=?", (user_id,))
            return cur.fetchone()

    def create(self, user_id: int, now: float, name: str, username: str) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT OR IGNORE INTO users (user_id, start_ts, paid_until_ts, paid_all, paid_role, role, first_name, username) "
                "VALUES (?, ?, 0, 0, '', 'psychologist', ?, ?)",
                (user_id, now, name, username),
            )
            self._conn.commit()

    def set_role(self, user_id: int, role: str) -> None:
        with self._lock:
            self._conn.execute("UPDATE users SET role=? WHERE user_id=?", (role, user_id))
            self._conn.commit()

    def mark_reminded(self, user_id: int) -> None:
        with self._lock:
            self._conn.execute("UPDATE users SET reminded=1 WHERE user_id=?", (user_id,))
            self._conn.commit()

    def mark_notified(self, user_id: int) -> None:
        with self._lock:
            self._conn.execute("UPDATE users SET notified=1 WHERE user_id=?", (user_id,))
            self._conn.commit()

    def grant(self, user_id: int, hours: float, mode: str, role: str) -> float:
        with self._lock:
            cur = self._conn.execute("SELECT paid_until_ts FROM users WHERE user_id=?", (user_id,))
            row = cur.fetchone()
            if row is None:
                return 0.0
            base = max(row["paid_until_ts"], time.time())
            until = base + hours * 3600
            if mode == "all":
                self._conn.execute(
                    "UPDATE users SET paid_until_ts=?, paid_all=1, paid_role='', notified=0, reminded=0 WHERE user_id=?",
                    (until, user_id),
                )
            else:
                self._conn.execute(
                    "UPDATE users SET paid_until_ts=?, paid_all=0, paid_role=?, notified=0, reminded=0 WHERE user_id=?",
                    (until, role, user_id),
                )
            self._conn.commit()
            return until

    def revoke(self, user_id: int) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE users SET paid_until_ts=0, paid_all=0, paid_role='', notified=1 WHERE user_id=?",
                (user_id,),
            )
            self._conn.commit()

    def ban(self, user_id: int) -> None:
        with self._lock:
            self._conn.execute("UPDATE users SET notified=2 WHERE user_id=?", (user_id,))
            self._conn.commit()

    def unban(self, user_id: int) -> None:
        with self._lock:
            self._conn.execute("UPDATE users SET notified=0, reminded=0 WHERE user_id=?", (user_id,))
            self._conn.commit()

    def expiring_soon(self, horizon_ts: float) -> list:
        with self._lock:
            cur = self._conn.execute(
                "SELECT user_id, paid_until_ts FROM users WHERE reminded=0 AND notified=0 AND paid_until_ts>0"
            )
            return [r["user_id"] for r in cur.fetchall() if r["paid_until_ts"] <= horizon_ts]

    def expired_unnotified(self, now: float) -> list:
        with self._lock:
            cur = self._conn.execute("SELECT user_id, paid_until_ts FROM users WHERE notified=0 AND paid_until_ts>0")
            return [r["user_id"] for r in cur.fetchall() if r["paid_until_ts"] <= now]

    def active_list(self) -> list:
        with self._lock:
            cur = self._conn.execute(
                "SELECT user_id, first_name, username, paid_until_ts, paid_all, paid_role, role FROM users "
                "WHERE paid_until_ts > ? ORDER BY paid_until_ts DESC",
                (time.time(),),
            )
            return cur.fetchall()

    def find_by_username(self, username: str):
        with self._lock:
            cur = self._conn.execute(
                "SELECT * FROM users WHERE lower(username)=? ORDER BY paid_until_ts DESC LIMIT 1",
                (username.lower(),),
            )
            return cur.fetchone()

    def add_payment(self, user_id: int, amount: float, hours: float, mode: str, source: str, status: str) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO payments (user_id, amount, hours, mode, source, status, ts) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (user_id, amount, hours, mode, source, status, time.time()),
            )
            self._conn.commit()

    def last_auto_open(self, user_id: int) -> float:
        with self._lock:
            cur = self._conn.execute(
                "SELECT ts FROM payments WHERE user_id=? AND source='auto' AND status='opened' ORDER BY ts DESC LIMIT 1",
                (user_id,),
            )
            row = cur.fetchone()
            return row["ts"] if row else 0.0

    def mark_payment_status(self, user_id: int, status: str) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE payments SET status=? WHERE id=(SELECT MAX(id) FROM payments WHERE user_id=? AND source='auto')",
                (status, user_id),
            )
            self._conn.commit()

    def add_history(self, user_id: int, role: str, direction: str, text: str) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO history (user_id, role, direction, text, ts) VALUES (?, ?, ?, ?, ?)",
                (user_id, role, direction, text, time.time()),
            )
            self._conn.commit()

    def get_history(self, user_id: int, role: str, limit: int = 16) -> list:
        with self._lock:
            cur = self._conn.execute(
                "SELECT direction, text FROM history WHERE user_id=? AND role=? ORDER BY ts DESC LIMIT ?",
                (user_id, role, limit),
            )
            rows = cur.fetchall()
        msgs = []
        for row in reversed(rows):
            msgs.append({"role": "user" if row["direction"] == "u" else "assistant", "content": row["text"]})
        return msgs

    def clear_history(self, user_id: int) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM history WHERE user_id=?", (user_id,))
            self._conn.commit()


# ----------------------------- DeepSeek -----------------------------

class DeepSeek:
    def __init__(self, api_key: str, model: str, base: str):
        self.api_key = api_key
        self.model = model
        self.base = base
        self.session = requests.Session()

    def ask(self, system: str, history: list, user_text: str, temperature: float) -> str:
        payload = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}] + history[-16:] + [{"role": "user", "content": user_text}],
            "temperature": temperature,
            "max_tokens": 1000,
            "stream": False,
        }
        last_err = None
        for attempt in range(3):
            try:
                resp = self.session.post(
                    self.base + "/chat/completions",
                    headers={"Authorization": "Bearer " + self.api_key, "Content-Type": "application/json"},
                    json=payload,
                    timeout=90,
                )
                if resp.status_code == 429:
                    time.sleep(3 + attempt * 4)
                    continue
                resp.raise_for_status()
                data = resp.json()
                return data["choices"][0]["message"]["content"].strip()
            except Exception as e:  # noqa: BLE001
                last_err = e
                time.sleep(2 + attempt * 3)
        raise RuntimeError("DeepSeek: " + str(last_err))


# ----------------------------- Логирование -----------------------------

def setup_logging(level: str) -> logging.Logger:
    logger = logging.getLogger("soultalk")
    logger.setLevel(getattr(logging, level.upper(), logging.INFO))
    if not logger.handlers:
        fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
        fh = RotatingFileHandler("soultalk.log", maxBytes=2_000_000, backupCount=2, encoding="utf-8")
        fh.setFormatter(fmt)
        sh = logging.StreamHandler()
        sh.setFormatter(fmt)
        logger.addHandler(fh)
        logger.addHandler(sh)
    return logger


# ----------------------------- Бот -----------------------------

ROLE_BUTTONS = [
    [("psychologist", "🧠 Психолог Аня"), ("therapist", "🛋 Психотерапевт Павел")],
    [("tarot", "🔮 Таро Изольда"), ("astro", "⭐ Астролог Кирилл")],
    [("pastor", "🕊 Пастор Андрей")],
]


class SoulTalkBot:
    def __init__(self, config: Config, logger: logging.Logger):
        self.config = config
        self.logger = logger
        self.bot = telebot.TeleBot(config.token)
        self.db = DB(config.db_path)
        self.ds = DeepSeek(config.ds_api_key, config.ds_model, config.ds_base)
        self._watcher_stop = threading.Event()
        self._pending_pay = {}
        self._register_handlers()

    # ---- тарифы и разбор чека ----
    TARIFFS = {50: (24.0, "one"), 200: (24.0, "all"), 300: (72.0, "all")}

    def auto_confirm_kb(self, uid: int) -> InlineKeyboardMarkup:
        kb = InlineKeyboardMarkup()
        kb.row(InlineKeyboardButton("✅ Перевод сверил", callback_data="payok:" + str(uid) + ":auto:0"))
        kb.row(InlineKeyboardButton("❌ Отозвать доступ", callback_data="payrevoke:" + str(uid)))
        return kb

    def _parse_check(self, text: str):
        t = text.lower().replace(",", " ")
        amounts = []
        for x in re.findall(r"\d+(?:\.\d{1,2})?", t):
            try:
                v = float(x)
            except ValueError:
                continue
            if v in (50.0, 200.0, 300.0):
                amounts.append(int(v))
        codes = [x for x in re.findall(r"\b\d{4}\b", t) if int(x) not in (50, 200, 300)]
        if len(set(amounts)) != 1 or len(set(codes)) > 1:
            return (None, None)
        return (amounts[0], codes[0] if codes else None)

    def _auto_open_by_check(self, m, amount: int, code_seen: str, role: str) -> bool:
        """Возвращает True, если заявка обработана (доступ открыт или чек отклонён)."""
        bot = self.bot
        uid = m.chat.id
        code = str(uid)[-4:].zfill(4)
        plan = self.TARIFFS.get(amount)
        if plan is None:
            return False
        if code_seen != code:
            self.notify_moderator_paid(uid, (m.from_user.first_name or ""), (m.from_user.username or ""), role, code)
            self.db.add_payment(uid, float(amount), 0.0, "none", "check", "rejected_code")
            bot.send_message(
                uid,
                "Сумму вижу, но код не совпал. Убедись, что в сообщении к переводу вписан именно твой код: "
                + code + ". Переведи заново с этим кодом и пришли чек текстом: сумма, код.",
            )
            return True
        last = self.db.last_auto_open(uid)
        if last and time.time() - last < 20 * 3600:
            self.notify_moderator_paid(uid, (m.from_user.first_name or ""), (m.from_user.username or ""), role, code)
            bot.send_message(uid, "Чек получил. Раньше за сутки я уже открывал тебе доступ — этот проверит модератор вручную.")
            return True
        hours, mode = plan
        row = self.db.get(uid)
        grant_role = role if mode == "one" else (row["role"] if row else DEFAULT_ROLE)
        until = self.db.grant(uid, hours, mode, grant_role)
        if not until:
            return False
        self.db.add_payment(uid, float(amount), hours, mode, "auto", "opened")
        from datetime import datetime
        dt = datetime.fromtimestamp(until).strftime("%d.%m %H:%M")
        scope = "все специалисты" if mode == "all" else ROLES_PROMPT_TITLE.get(grant_role, grant_role)
        bot.send_message(
            uid,
            "✨ Чек принял — доступ открыт автоматически (" + scope + "), до " + dt + ".\n"
            "Модератор сверит перевод. Если что-то будет не так — он поправит и напишет. Приятного разговора!",
            reply_markup=self.roles_kb(),
        )
        for mid in self.config.moderator_ids:
            try:
                self.bot.send_message(
                    mid,
                    "🤖 Автооткрытие по чеку\n"
                    "Пользователь: " + str(uid) + " (" + (m.from_user.first_name or "")
                    + (" @" + m.from_user.username if m.from_user.username else "") + ")\n"
                    "Сумма: " + str(amount) + " ₽ → " + scope + ", до " + dt + ". Код платежа: " + code + ".\n"
                    "Сверь перевод по СБП. Если всё чисто — ничего делать не надо. Если нет — жми кнопку ниже.",
                    reply_markup=self.auto_confirm_kb(uid),
                )
            except Exception:
                pass
        return True

    # ---- доступ ----
    def is_mod(self, user_id: int) -> bool:
        return user_id in self.config.moderator_ids

    def can_chat(self, row, role: str) -> bool:
        if row["user_id"] in self.config.moderator_ids:
            return True
        if row["paid_all"] == 1:
            return time.time() < row["paid_until_ts"]
        if row["paid_role"] == role:
            return time.time() < row["paid_until_ts"]
        return False

    def has_any_access(self, row) -> bool:
        if row["user_id"] in self.config.moderator_ids:
            return True
        return time.time() < row["paid_until_ts"]

    def is_banned(self, row) -> bool:
        return row["notified"] == 2

    # ---- клавиатуры ----
    def roles_kb(self) -> InlineKeyboardMarkup:
        kb = InlineKeyboardMarkup()
        for row_btns in ROLE_BUTTONS:
            kb.row(*[InlineKeyboardButton(t, callback_data="role:" + r) for r, t in row_btns])
        return kb

    # ---- тексты оплаты ----
    def payment_text(self, role: str) -> str:
        cfg = self.config
        sbp = cfg.sbp_phone
        mod_line = ""
        if cfg.moderator_tg:
            mod_line = "\n💬 И напиши модератору в Telegram: " + cfg.moderator_tg + " (скажи, что перевёл).\n"
        phone_line = ("\n💳 Перевод по СБП на номер: " + sbp + " (Тинькофф)\n") if sbp else "\n💳 Номер для перевода уточни у модератора.\n"
        title = ROLES_PROMPT_TITLE.get(role, "")
        return (
            "✨ Ты выбрал: " + title + "\n\n"
            "Тарифы:\n"
            "• Один специалист — " + cfg.price_one + "\n"
            "• Все пять специалистов — " + cfg.price_all + "\n"
            + phone_line +
            "После перевода напиши мне здесь слово «оплатил» — я передам модератору, он проверит и откроет доступ."
            + mod_line
        )

    def notify_moderator_paid(self, user_id: int, name: str, username: str, role: str, code: str) -> None:
        title = ROLES_PROMPT_TITLE.get(role, role)
        msg = (
            "💳 Заявка на оплату\n"
            "Пользователь: " + str(user_id) + " (" + name + (" @" + username if username else "") + ")\n"
            "Выбранный специалист: " + title + "\n"
            "Код платежа: " + code + "\n"
            "Проверь поступление по СБП и жми кнопку:\n"
            "• 50 ₽ — «Один — 24 ч»\n"
            "• 200 ₽ — «Все — 24 ч»\n"
            "• 300 ₽ — «Все — 3 дня»\n"
            "Скриншот перевода, если клиент пришлёт, придёт следующим сообщением.\n\n"
            "Командой тоже можно: /grant " + str(user_id) + " 24 one|all"
        )
        kb = self.pay_confirm_kb(user_id)
        for mid in self.config.moderator_ids:
            try:
                self.bot.send_message(mid, msg, reply_markup=kb)
            except Exception:
                pass

    def pay_confirm_kb(self, user_id: int) -> InlineKeyboardMarkup:
        kb = InlineKeyboardMarkup()
        kb.row(
            InlineKeyboardButton("✅ Один — 24 ч", callback_data="payok:" + str(user_id) + ":one:24"),
            InlineKeyboardButton("✅ Все — 24 ч", callback_data="payok:" + str(user_id) + ":all:24"),
        )
        kb.row(
            InlineKeyboardButton("✅ Все — 3 дня (300 ₽)", callback_data="payok:" + str(user_id) + ":all:72"),
        )
        kb.row(InlineKeyboardButton("❌ Отклонить", callback_data="payno:" + str(user_id)))
        return kb

    # ---- хендлеры ----
    def _register_handlers(self) -> None:
        bot = self.bot
        cfg = self.config

        @bot.message_handler(commands=["start"])
        def on_start(m):
            row = self.db.get(m.chat.id)
            now = time.time()
            if row is None:
                name = (m.from_user.first_name or "")[:64]
                username = (m.from_user.username or "")[:64]
                self.db.create(m.chat.id, now, name, username)
                row = self.db.get(m.chat.id)
            if self.is_banned(row):
                bot.send_message(m.chat.id, "Доступ ограничен. Обратись к модератору.")
                return
            bot.send_message(
                m.chat.id,
                "Привет, " + (m.from_user.first_name or "друг") + "! Это " + cfg.bot_name + " — место, где с тобой говорят "
                "те, кто умеет слушать.\n\n"
                "🧠 Психолог Аня — выговориться и разобраться в чувствах\n"
                "🛋 Психотерапевт Павел — тревога и мысли по полочкам\n"
                "🔮 Таро Изольда — расклад на твой вопрос\n"
                "⭐ Астролог Кирилл — прогноз по твоей дате рождения\n"
                "🕊 Пастор Андрей — поддержка и утешение\n\n"
                "Выбери, с кем хочешь поговорить 👇\n"
                "Тарифы: один специалист — " + cfg.price_one + ", все пять — " + cfg.price_all + ".",
                reply_markup=self.roles_kb(),
            )

        @bot.message_handler(commands=["time"])
        def on_time(m):
            row = self.db.get(m.chat.id)
            if row is None:
                bot.send_message(m.chat.id, "Начни с команды /start.")
                return
            if self.is_mod(m.chat.id):
                bot.send_message(m.chat.id, "♾ У тебя постоянный бесплатный доступ ко всем специалистам (модератор).")
                return
            left = row["paid_until_ts"] - time.time()
            if left > 0:
                h, mn = int(left // 3600), int((left % 3600) // 60)
                scope = "все специалисты" if row["paid_all"] == 1 else ("специалист: " + (row["paid_role"] or "—"))
                bot.send_message(m.chat.id, "⏳ Оплаченный доступ: " + str(h) + " ч " + str(mn) + " мин (" + scope + ").")
            else:
                bot.send_message(m.chat.id, "Оплаченного доступа сейчас нет. Выбери специалиста — покажу тарифы.", reply_markup=self.roles_kb())

        @bot.message_handler(commands=["newchat"])
        def on_newchat(m):
            self.db.clear_history(m.chat.id)
            bot.send_message(m.chat.id, "Готово, начинаем с чистого листа. О чём поговорим?")

        # ---- модераторские команды ----
        @bot.message_handler(commands=["grant"])
        def on_grant(m):
            if m.from_user.id not in cfg.moderator_ids:
                return
            parts = (m.text or "").split()
            if len(parts) < 3:
                bot.send_message(
                    m.chat.id,
                    "Формат: /grant <user_id|@username> <срок> [one|all]\n"
                    "Срок: часы (24), дни (3d), недели (2w) или forever (10 лет).\n"
                    "Примеры: /grant 12345 24 all · /grant 12345 3d one · /grant @user forever all",
                )
                return
            target = parts[1]
            row = None
            if target.startswith("@"):
                row = self.db.find_by_username(target[1:])
            elif target.lstrip("-").isdigit():
                row = self.db.get(int(target))
            if row is not None:
                uid = row["user_id"]
            else:
                bot.send_message(m.chat.id, "Пользователь " + target + " не найден (он должен написать боту хоть раз).")
                return
            def _dur(tok: str):
                tok = tok.lower().strip()
                if tok in ("forever", "навсегда", "вечный"):
                    return 87600.0  # 10 лет
                mm = re.match(r"^(\d+(?:[.,]\d+)?)(h|d|w|ч|д|н)?$", tok)
                if not mm:
                    return None
                val = float(mm.group(1).replace(",", "."))
                unit = mm.group(2) or "h"
                if unit in ("d", "д"):
                    return val * 24.0
                if unit in ("w", "н"):
                    return val * 168.0
                return val
            hours = _dur(parts[2])
            mode = parts[3].lower() if len(parts) > 3 else "all"
            if hours is None or hours <= 0:
                bot.send_message(m.chat.id, "Не понял срок. Примеры: 24, 3d, 2w, forever.")
                return
            if mode not in ("one", "all"):
                bot.send_message(m.chat.id, "Режим: one или all")
                return
            row = self.db.get(uid)
            role = (row["role"] if row else DEFAULT_ROLE)
            if mode == "one" and row and row["paid_role"]:
                role = row["paid_role"]
            until = self.db.grant(uid, hours, mode, role)
            if until:
                from datetime import datetime
                dt = datetime.fromtimestamp(until).strftime("%d.%m %H:%M")
                bot.send_message(m.chat.id, "✅ " + str(uid) + ": " + str(hours) + " ч (" + mode + "). Действует до " + dt + ".")
                try:
                    bot.send_message(uid, "✨ Оплата подтверждена — доступ открыт! Возвращайся к разговору: выбери специалиста или просто напиши.")
                except Exception:
                    pass
            else:
                bot.send_message(m.chat.id, "Пользователь " + str(uid) + " не найден.")

        @bot.message_handler(commands=["revoke"])
        def on_revoke(m):
            if m.from_user.id not in cfg.moderator_ids:
                return
            parts = (m.text or "").split()
            if len(parts) < 2:
                bot.send_message(m.chat.id, "Формат: /revoke <user_id>")
                return
            try:
                uid = int(parts[1])
            except ValueError:
                return
            self.db.revoke(uid)
            bot.send_message(m.chat.id, "🗑 Доступ " + str(uid) + " отозван.")

        @bot.message_handler(commands=["list"])
        def on_list(m):
            if m.from_user.id not in cfg.moderator_ids:
                return
            rows = self.db.active_list()
            if not rows:
                bot.send_message(m.chat.id, "Активных доступов нет.")
                return
            lines = []
            for r in rows[:20]:
                left = r["paid_until_ts"] - time.time()
                h, mn = int(left // 3600), int((left % 3600) // 60)
                scope = "все" if r["paid_all"] == 1 else ("one:" + (r["paid_role"] or "?"))
                lines.append(str(r["user_id"]) + " | " + (r["first_name"] or "") + (" @" + r["username"] if r["username"] else "") + " | " + scope + " | " + str(h) + "ч" + str(mn) + "мин")
            bot.send_message(m.chat.id, "\n".join(lines))

        @bot.message_handler(commands=["ban", "unban"])
        def on_ban(m):
            if m.from_user.id not in cfg.moderator_ids:
                return
            parts = (m.text or "").split()
            if len(parts) < 2:
                bot.send_message(m.chat.id, "Формат: /ban <user_id> или /unban <user_id>")
                return
            try:
                uid = int(parts[1])
            except ValueError:
                return
            if m.text.startswith("/ban"):
                self.db.ban(uid)
                bot.send_message(m.chat.id, "🚫 " + str(uid) + " заблокирован.")
            else:
                self.db.unban(uid)
                bot.send_message(m.chat.id, "✅ " + str(uid) + " разблокирован.")

        # ---- подтверждение оплаты модератором ----
        @bot.callback_query_handler(func=lambda c: c.data.startswith("payok:") or c.data.startswith("payno:") or c.data.startswith("payrevoke:"))
        def on_pay_callback(c):
            if c.from_user.id not in cfg.moderator_ids:
                self.bot.answer_callback_query(c.id, "Только для модератора.")
                return
            parts = c.data.split(":")
            action = parts[0]
            try:
                uid = int(parts[1])
            except (ValueError, IndexError):
                self.bot.answer_callback_query(c.id, "Ошибка данных.")
                return
            if action == "payrevoke":
                self.db.revoke(uid)
                self.db.mark_payment_status(uid, "revoked")
                self.bot.edit_message_text(
                    chat_id=c.message.chat.id,
                    message_id=c.message.message_id,
                    text="❌ Автооткрытие отозвано, доступ у " + str(uid) + " закрыт.",
                )
                try:
                    bot.send_message(uid, "Модератор проверил твой перевод и не нашёл его — доступ отозван. Проверь сумму и номер, и пришли снова «оплатил» вместе с чеком.")
                except Exception:
                    pass
                self.bot.answer_callback_query(c.id, "Доступ отозван.")
                return
            if action == "payok":
                if len(parts) > 2 and parts[2] == "auto":
                    self.db.mark_payment_status(uid, "confirmed")
                    self.bot.edit_message_text(
                        chat_id=c.message.chat.id,
                        message_id=c.message.message_id,
                        text="✅ Автооткрытие подтверждено: перевод сверил модератор.",
                    )
                    self.bot.answer_callback_query(c.id, "Подтверждено.")
                    return
                mode = parts[2] if len(parts) > 2 else "all"
                hours = float(parts[3]) if len(parts) > 3 else 24.0
                row = self.db.get(uid)
                role = (row["role"] if row else DEFAULT_ROLE)
                if mode == "one" and row and row["paid_role"]:
                    role = row["paid_role"]
                until = self.db.grant(uid, hours, mode, role)
                if not until:
                    self.bot.answer_callback_query(c.id, "Пользователь не найден.")
                    return
                from datetime import datetime
                dt = datetime.fromtimestamp(until).strftime("%d.%m %H:%M")
                scope = "все специалисты" if mode == "all" else "специалист: " + ROLES_PROMPT_TITLE.get(role, role)
                self.bot.edit_message_text(
                    chat_id=c.message.chat.id,
                    message_id=c.message.message_id,
                    text="✅ Доступ выдан: " + str(uid) + " — " + scope + ", до " + dt + ".",
                )
                try:
                    bot.send_message(uid, "✨ Оплата подтверждена — доступ открыт! Возвращайся к разговору: выбери специалиста или просто напиши.", reply_markup=self.roles_kb())
                except Exception:
                    pass
                self.bot.answer_callback_query(c.id, "Доступ открыт.")
            elif action == "payno":
                self.bot.edit_message_text(
                    chat_id=c.message.chat.id,
                    message_id=c.message.message_id,
                    text="❌ Заявка " + str(uid) + " отклонена модератором.",
                )
                try:
                    bot.send_message(uid, "Модератор пока не нашёл твой перевод. Проверь сумму и номер, и пришли снова «оплатил» — я передам заново.")
                except Exception:
                    pass
                self.bot.answer_callback_query(c.id, "Отклонено.")

        # ---- выбор роли ----
        @bot.callback_query_handler(func=lambda c: c.data.startswith("role:"))
        def on_role(c):
            role = c.data.split(":", 1)[1]
            if role not in ROLE_PROMPTS:
                return
            chat_id = c.message.chat.id
            self.db.set_role(chat_id, role)
            self.bot.answer_callback_query(c.id, ROLE_PROMPTS[role]["title"])
            row = self.db.get(chat_id)
            if row is None:
                self.bot.send_message(chat_id, "Начни с команды /start.")
                return
            if self.can_chat(row, role):
                self.bot.send_message(
                    chat_id,
                    ROLE_PROMPTS[role]["title"] + " на связи. Расскажи, что тебя беспокоит, или спроси о чём угодно — я уже слушаю.",
                )
            else:
                if not self.has_any_access(row):
                    self.bot.send_message(chat_id, self.payment_text(role))
                else:
                    # доступ есть на другого специалиста
                    cur = ROLES_PROMPT_TITLE.get(row["paid_role"] or "", "")
                    new = ROLES_PROMPT_TITLE.get(role, "")
                    self.bot.send_message(
                        chat_id,
                        "✨ Сейчас у тебя открыт доступ к: " + cur + ".\n"
                        "Чтобы говорить с «" + new + "», нужен отдельный тариф (или тариф «все специалисты»).\n\n"
                        + self.payment_text(role),
                    )

        # ---- обычные сообщения ----
        @bot.message_handler(content_types=["text"])
        def on_text(m):
            if m.from_user.id in cfg.moderator_ids and (m.text or "").startswith("/"):
                return
            row = self.db.get(m.chat.id)
            if row is None:
                bot.send_message(m.chat.id, "Начни с команды /start.")
                return
            if self.is_banned(row):
                return
            text = (m.text or "").strip()
            if not text:
                return
            low = text.lower()
            role = row["role"] if row["role"] in ROLE_PROMPTS else DEFAULT_ROLE
            # заявка на оплату
            if low.startswith("оплатил"):
                code = str(m.chat.id)[-4:].zfill(4)
                amount, code_seen = self._parse_check(text)
                if amount and self.config.auto_open and self._auto_open_by_check(m, amount, code_seen, role):
                    return
                if amount and not self.config.auto_open:
                    self._pending_pay[m.chat.id] = time.time()
                    self.notify_moderator_paid(m.chat.id, (m.from_user.first_name or ""), (m.from_user.username or ""), role, code)
                    bot.send_message(m.chat.id, "Чек получил — передал модератору. Он сверит перевод и откроет доступ 🙂")
                    return
                self._pending_pay[m.chat.id] = time.time()
                self.notify_moderator_paid(m.chat.id, (m.from_user.first_name or ""), (m.from_user.username or ""), role, code)
                bot.send_message(
                    m.chat.id,
                    "Принял! Переведи сумму по СБП и обязательно добавь в сообщение к переводу код " + code + " — так я свяжу оплату именно с тобой.\n\n"
                    "После перевода пришли сюда чек — скриншот или текстом: сумма и код, например «200, код " + code + "». Модератор сверит и откроет доступ 🙂",
                )
                return
            if self._pending_pay.get(m.chat.id, 0) >= time.time() - 6 * 3600:
                amount, code_seen = self._parse_check(text)
                if amount:
                    self._pending_pay.pop(m.chat.id, None)
                    if self.config.auto_open and self._auto_open_by_check(m, amount, code_seen, role):
                        return
                    self.notify_moderator_paid(m.chat.id, (m.from_user.first_name or ""), (m.from_user.username or ""), role, str(m.chat.id)[-4:].zfill(4))
                    bot.send_message(m.chat.id, "Чек получил — передал модератору. Он сверит перевод и откроет доступ 🙂")
                    return
            if not self.can_chat(row, role):
                if self.has_any_access(row) and row["paid_role"]:
                    cur = ROLES_PROMPT_TITLE.get(row["paid_role"], "")
                    new = ROLES_PROMPT_TITLE.get(role, "")
                    bot.send_message(
                        m.chat.id,
                        "✨ Сейчас у тебя открыт доступ к: " + cur + ".\n"
                        "Чтобы говорить с «" + new + "», нужен отдельный тариф (или тариф «все специалисты»).\n\n"
                        + self.payment_text(role),
                    )
                else:
                    bot.send_message(m.chat.id, self.payment_text(role))
                return
            try:
                history = self.db.get_history(m.chat.id, role)
                reply = self.ds.ask(ROLE_PROMPTS[role]["system"], history, text, ROLE_PROMPTS[role]["temp"])
            except Exception as e:  # noqa: BLE001
                self.logger.warning("DS error for " + str(m.chat.id) + ": " + str(e))
                bot.send_message(m.chat.id, "Что-то сбойнуло на стороне мозга 🤯 Попробуй написать ещё раз через минуту.")
                return
            self.db.add_history(m.chat.id, role, "u", text)
            self.db.add_history(m.chat.id, role, "a", reply)
            bot.send_message(m.chat.id, reply, reply_markup=self.roles_kb())

        @bot.message_handler(content_types=["photo"])
        def on_photo(m):
            if m.from_user.id in cfg.moderator_ids:
                return
            if self._pending_pay.get(m.chat.id, 0) < time.time() - 6 * 3600:
                self.bot.send_message(m.chat.id, "Пока умею только текст 🙂 Напиши словами.")
                return
            note = "🖼 Скриншот перевода от " + str(m.chat.id) + " (" + (m.from_user.first_name or "") + ", код платежа " + str(m.chat.id)[-4:].zfill(4) + ")"
            for mid in cfg.moderator_ids:
                try:
                    self.bot.forward_message(mid, m.chat.id, m.message_id)
                    self.bot.send_message(mid, note)
                except Exception:
                    pass
            self.bot.send_message(m.chat.id, "Скриншот получил — передал модератору. Как проверит перевод, доступ откроется 🙂")

        @bot.message_handler(content_types=["sticker", "voice", "audio", "video"])
        def on_other(m):
            self.bot.send_message(m.chat.id, "Пока умею только текст 🙂 Напиши словами.")

    # ---- watcher: напоминания и финальное сообщение ----
    def _watcher(self) -> None:
        bot = self.bot
        cfg = self.config
        while not self._watcher_stop.is_set():
            try:
                now = time.time()
                for uid in self.db.expiring_soon(now + 3600):
                    self.db.mark_reminded(uid)
                    try:
                        bot.send_message(
                            uid,
                            "⏰ Через час заканчивается твой доступ.\nПродлить: один специалист — " + cfg.price_one +
                            ", все пять — " + cfg.price_all + ". Перевод по СБП на номер " + (cfg.sbp_phone or "(уточни у модератора)") +
                            " и напиши мне «оплатил».",
                        )
                    except Exception:
                        pass
                for uid in self.db.expired_unnotified(now):
                    self.db.mark_notified(uid)
                    try:
                        bot.send_message(uid, self._expired_text())
                    except Exception:
                        pass
            except Exception as e:  # noqa: BLE001
                self.logger.warning("watcher: " + str(e))
            self._watcher_stop.wait(60)

    def _expired_text(self) -> str:
        cfg = self.config
        sbp = cfg.sbp_phone
        phone_line = ("Перевод по СБП на номер: " + sbp + " (Тинькофф).\n") if sbp else "Номер для перевода уточни у модератора.\n"
        return (
            "⏳ Твой доступ закончился.\n\n"
            "Чтобы вернуться:\n"
            + phone_line +
            "• Один специалист — " + cfg.price_one + "\n"
            "• Все пять — " + cfg.price_all + "\n\n"
            "Переведи и напиши мне «оплатил» — модератор откроет доступ, история разговора сохранена. 💬"
        )

    # ---- запуск ----
    def run(self) -> None:
        threading.Thread(target=self._watcher, daemon=True).start()
        self.logger.info("SoulTalk запущен.")
        import signal as _signal

        def _shutdown(signum, frame):
            self._watcher_stop.set()
            raise SystemExit(0)

        _signal.signal(_signal.SIGTERM, _shutdown)
        _signal.signal(_signal.SIGINT, _shutdown)
        while True:
            try:
                self.bot.infinity_polling(timeout=60, long_polling_timeout=30, skip_pending=True)
            except Exception as e:  # noqa: BLE001
                if self._watcher_stop.is_set():
                    break
                self.logger.warning("Polling error: " + str(e) + ". Рестарт через 5 сек.")
                time.sleep(5)
        self.logger.info("Бот остановлен.")


ROLES_PROMPT_TITLE = {k: v["title"] for k, v in ROLE_PROMPTS.items()}


def main() -> int:
    try:
        config = Config.from_env()
    except ValueError as e:
        print("\n" + str(e) + "\n", file=sys.stderr)
        return 2
    logger = setup_logging(os.getenv("LOG_LEVEL", "INFO"))
    delay = 5
    while True:
        try:
            app = SoulTalkBot(config, logger)
            app.run()
            logger.info("Бот остановлен штатно — перезапускаюсь.")
            delay = 5
        except KeyboardInterrupt:
            logger.info("Keyboard interrupt — выходим.")
            return 0
        except Exception as e:  # noqa: BLE001
            logger.critical("Критическая ошибка: " + str(e), exc_info=True)
        time.sleep(delay)
        delay = min(delay * 2, 300)


if __name__ == "__main__":
    sys.exit(main())
