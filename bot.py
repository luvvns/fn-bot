import csv
import json
import os
import re
import time
import aiohttp
from dotenv import load_dotenv

from telegram import (
    Update,
    ReplyKeyboardMarkup, KeyboardButton,
    InlineKeyboardMarkup, InlineKeyboardButton,
)
from telegram.ext import (
    ApplicationBuilder,
    CommandHandler, MessageHandler, CallbackQueryHandler,
    ConversationHandler, ContextTypes, filters
)

# =================== ENV ===================
load_dotenv()
BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
if not BOT_TOKEN:
    raise RuntimeError("BOT_TOKEN не задан. Создай .env и добавь BOT_TOKEN=...")

ADMIN_ID = int(os.getenv("ADMIN_ID", "0").strip() or "0")
if not ADMIN_ID:
    raise RuntimeError("ADMIN_ID не задан. Добавь ADMIN_ID=... в .env")

FORTNITE_API_KEY = os.getenv("FORTNITE_API_KEY", "").strip()
# ===========================================

DATA_FILE = "players.json"
FORTNITE_STATS_URL = "https://fortnite-api.com/v2/stats/br/v2"

CANCEL_TEXT = "❌ Отмена"

# ----------------- Состояния -----------------
(
    REG_NICK, REG_ROLE, REG_MODE, REG_SERVER, REG_DESCRIPTION,
    MENU,
    CHOOSING_EDIT, EDIT_NICK, EDIT_ROLE, EDIT_MODE, EDIT_SERVER, EDIT_DESCRIPTION,
    FIND_START, FIND_ROLE, FIND_MODE, FIND_SERVER, FIND_DESC,
    VERIFY_UPLOAD,
    STATS_NICK,
    REPORT_TARGET_NICK, REPORT_REASON,
) = range(21)

# ----------------- Клавиатуры -----------------
roles_keyboard = ReplyKeyboardMarkup(
    [
        [KeyboardButton("💥 Fragger"), KeyboardButton("🎯 IGL")],
        [KeyboardButton("🤝 Support")],
        [KeyboardButton("❓ Что значит роль?")],
        [KeyboardButton(CANCEL_TEXT)],
    ],
    one_time_keyboard=True, resize_keyboard=True
)

modes_keyboard = ReplyKeyboardMarkup(
    [
        [KeyboardButton("👥 Duo"), KeyboardButton("👨‍👨‍👦 Trio")],
        [KeyboardButton("🛡️ Squad")],
        [KeyboardButton(CANCEL_TEXT)],
    ],
    one_time_keyboard=True, resize_keyboard=True
)

servers_keyboard = ReplyKeyboardMarkup(
    [
        [KeyboardButton("🇪🇺 EU"), KeyboardButton("🇺🇸 NA")],
        [KeyboardButton("🌏 Asia")],
        [KeyboardButton(CANCEL_TEXT)],
    ],
    one_time_keyboard=True, resize_keyboard=True
)

skip_keyboard = ReplyKeyboardMarkup(
    [
        [KeyboardButton("Пропустить")],
        [KeyboardButton(CANCEL_TEXT)],
    ],
    one_time_keyboard=True, resize_keyboard=True
)

# Клавиатура после показа анкеты (поиск / random)
after_search_keyboard = ReplyKeyboardMarkup(
    [
        [KeyboardButton("📩 Связаться"), KeyboardButton("🔁 Следующая анкета")],
        [KeyboardButton("🚨 Пожаловаться"), KeyboardButton("🏠 Главное меню")],
        [KeyboardButton(CANCEL_TEXT)],
    ],
    resize_keyboard=True
)

# Меню выбора поиска
find_start_keyboard = ReplyKeyboardMarkup(
    [
        [KeyboardButton("🎯 По фильтру"), KeyboardButton("🎲 Random")],
        [KeyboardButton(CANCEL_TEXT)],
    ],
    one_time_keyboard=True, resize_keyboard=True
)

# Прочее (без рейтингов/отзывов)
other_menu_keyboard = ReplyKeyboardMarkup(
    [
        [KeyboardButton("🚨 Пожаловаться на игрока")],
        [KeyboardButton("📊 Стата игрока")],
        [KeyboardButton("🏠 Главное меню"), KeyboardButton(CANCEL_TEXT)],
    ],
    resize_keyboard=True
)

# Редактирование профиля
edit_menu_keyboard = ReplyKeyboardMarkup(
    [
        [KeyboardButton("Изменить ник"), KeyboardButton("Изменить роль")],
        [KeyboardButton("Изменить режим"), KeyboardButton("Изменить сервер")],
        [KeyboardButton("Изменить описание")],
        [KeyboardButton("Назад в меню"), KeyboardButton(CANCEL_TEXT)],
    ],
    one_time_keyboard=True, resize_keyboard=True
)

# ----------------- Хранилище -----------------
def load_players():
    if not os.path.exists(DATA_FILE):
        return {}
    with open(DATA_FILE, "r", encoding="utf-8") as f:
        try:
            return json.load(f)
        except Exception:
            return {}

def save_players(players):
    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(players, f, ensure_ascii=False, indent=4)

user_data_store = load_players()

def is_cancel(text: str) -> bool:
    t = (text or "").strip().lower()
    return t in ("отмена", "❌ отмена")

def is_admin(user_id: int) -> bool:
    return user_id == ADMIN_ID

def ensure_user(uid: str):
    user_data_store.setdefault(uid, {})
    user_data_store[uid].setdefault("searching", True)        # показывать анкету
    user_data_store[uid].setdefault("verified", False)
    user_data_store[uid].setdefault("pending_verif", False)
    user_data_store[uid].setdefault("banned", False)
    user_data_store[uid].setdefault("ban_reason", "")
    user_data_store[uid].setdefault("seen", [])              # анти-повторы
    user_data_store[uid].setdefault("reports", [])           # жалобы

def is_banned(uid: str) -> bool:
    ensure_user(uid)
    return bool(user_data_store[uid].get("banned", False))

def update_username(user_id: str, username: str):
    ensure_user(user_id)
    user_data_store[user_id]["username"] = username or ""
    save_players(user_data_store)

# ----------------- Клавиатуры меню -----------------
def get_main_menu_keyboard(user_id: str) -> ReplyKeyboardMarkup:
    ensure_user(user_id)
    return ReplyKeyboardMarkup(
        [
            [KeyboardButton("👤 Мой профиль"), KeyboardButton("🔍 Найти тимейта")],
            [KeyboardButton("📁 Прочее")],
        ],
        resize_keyboard=True
    )

def get_profile_actions_keyboard(user_id: str) -> ReplyKeyboardMarkup:
    ensure_user(user_id)
    showing = user_data_store[user_id].get("searching", True)
    toggle_text = "🚫 Не показывать анкету" if showing else "👁️ Показывать анкету"
    return ReplyKeyboardMarkup(
        [
            [KeyboardButton("✏️ Редактировать профиль")],
            [KeyboardButton("🔒 Запросить верификацию")],
            [KeyboardButton(toggle_text)],
            [KeyboardButton("🏠 Главное меню")],
            [KeyboardButton(CANCEL_TEXT)],
        ],
        resize_keyboard=True
    )

# ----------------- Fortnite API -----------------
async def fetch_fortnite_stats(nickname: str):
    if not FORTNITE_API_KEY:
        return None

    params = {"name": nickname}
    headers = {"Authorization": FORTNITE_API_KEY}

    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(FORTNITE_STATS_URL, params=params, headers=headers) as resp:
                data = await resp.json()
    except Exception:
        return None

    if data.get("status") != 200 or "data" not in data:
        return {"_error": data.get("status"), "_error_msg": data.get("error")}

    try:
        d = data["data"]
        overall = d["stats"]["all"]["overall"]
        bp = d.get("battlePass") or {}
        return {
            "name": d["account"]["name"],
            "level": bp.get("level"),
            "wins": overall.get("wins"),
            "matches": overall.get("matches"),
            "kills": overall.get("kills"),
            "deaths": overall.get("deaths"),
            "kd": overall.get("kd"),
            "winRate": overall.get("winRate"),
        }
    except Exception:
        return None

def format_stats_text(stats):
    if not stats:
        return "📊 Стата: не удалось получить."
    lines = [f"📊 Стата Fortnite ({stats.get('name', '—')}):"]
    level = stats.get("level")
    if level is not None:
        lines.append(f"   🔹 Уровень Battle Pass: {level}")
    lines.append(f"   👑 Победы: {stats.get('wins', '—')}")
    lines.append(f"   🎯 Матчей: {stats.get('matches', '—')}")
    lines.append(f"   💀 Киллов: {stats.get('kills', '—')}")
    lines.append(f"   ☠️ Смертей: {stats.get('deaths', '—')}")
    lines.append(f"   📈 KD: {stats.get('kd', '—')}")
    lines.append(f"   🏆 WinRate: {stats.get('winRate', '—')}%")
    return "\n".join(lines)

# ====== Карточка игрока БЕЗ контактов и БЕЗ рейтинга ======
def format_teammate_card(data: dict) -> str:
    nick = data.get("nick", "—")
    role = data.get("role", "—")
    mode = data.get("mode", "—")
    server = data.get("server", "—")
    description = data.get("description", "—")

    verified = data.get("verified", False)
    verified_badge = "✅ Верифицирован" if verified else "❌ Не верифицирован"

    card = (
        "🎮 Игрок\n"
        f"   👤 Ник: {nick}\n"
        f"   💥 Роль: {role}   🕹 Режим: {mode}\n"
        f"   🌍 Сервер: {server}\n"
        f"   📝 Описание: {description}\n\n"
        "⚙ Статус\n"
        f"   🛡 {verified_badge}"
    )
    return card

# ----------------- Анти-повторы -----------------
def _pick_best_match(requester: str, matches: list[dict]):
    ensure_user(requester)
    seen = set(user_data_store[requester].get("seen", []))
    fresh = [m for m in matches if str(m["uid"]) not in seen]
    if fresh:
        return fresh[0]
    # если всё пересмотрел — сбрасываем
    user_data_store[requester]["seen"] = []
    save_players(user_data_store)
    return matches[0] if matches else None

def _mark_seen(requester: str, uid: str):
    ensure_user(requester)
    uid = str(uid)
    seen = user_data_store[requester].get("seen", [])
    if uid in seen:
        return
    seen.append(uid)
    if len(seen) > 80:
        seen = seen[-80:]
    user_data_store[requester]["seen"] = seen
    save_players(user_data_store)

# ----------------- Random -----------------
def _random_candidates(requester_id: str):
    ids = []
    for uid, data in user_data_store.items():
        if uid == requester_id:
            continue
        if data.get("banned", False):
            continue
        if not data.get("searching", True):
            continue
        if "nick" not in data:
            continue
        ids.append(uid)
    return ids

async def random_show(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = str(update.message.from_user.id)
    ensure_user(user_id)
    context.user_data["last_mode"] = "random"

    candidates = _random_candidates(user_id)
    if not candidates:
        await update.message.reply_text(
            "⚠️ Сейчас нет анкет для Random.\nНужно чтобы кто-то включил показ анкеты 👁️",
            reply_markup=get_main_menu_keyboard(user_id)
        )
        return MENU

    matches = []
    for uid in candidates:
        d = user_data_store.get(uid, {})
        matches.append({"uid": uid, "username": d.get("username"), "profile": format_teammate_card(d)})

    best = _pick_best_match(user_id, matches)
    if not best:
        await update.message.reply_text("⚠️ Нечего показать.", reply_markup=get_main_menu_keyboard(user_id))
        return MENU

    _mark_seen(user_id, best["uid"])
    context.user_data["last_found_uid"] = str(best["uid"])
    context.user_data["last_found_username"] = best.get("username")

    await update.message.reply_text("🎲 Random анкета:\n\n" + best["profile"], reply_markup=after_search_keyboard)
    return MENU

# ----------------- Инструкция -----------------
async def api_help(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "📘 Инструкция:\n\n"
        "🔍 «Найти тимейта» — выбери: фильтр или Random.\n"
        "👁️/🚫 — показывать или не показывать анкету (в «Мой профиль»).\n"
        "🔒 Верификация — «Мой профиль» или «Прочее».\n"
        "🚨 Жалоба — после просмотра анкеты или через «Прочее».\n"
    )

# ----------------- START -----------------
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.message.from_user
    user_id = str(user.id)
    ensure_user(user_id)

    if is_banned(user_id):
        reason = user_data_store[user_id].get("ban_reason", "")
        msg = "⛔ Вы забанены в боте."
        if reason:
            msg += f"\nПричина: {reason}"
        await update.message.reply_text(msg)
        return ConversationHandler.END

    username = user.username or ""
    if "nick" not in user_data_store[user_id]:
        user_data_store[user_id]["username"] = username
        user_data_store[user_id]["searching"] = True
        user_data_store[user_id]["verified"] = False
        user_data_store[user_id]["pending_verif"] = False
        save_players(user_data_store)
        await update.message.reply_text(
            "👋 Привет! Создадим анкету.\n\n"
            "Напиши свой ник в Fortnite (англ. буквы/цифры/_):",
            reply_markup=ReplyKeyboardMarkup([[KeyboardButton(CANCEL_TEXT)]], resize_keyboard=True)
        )
        return REG_NICK

    update_username(user_id, username)
    await update.message.reply_text("👋 Привет! Выбери действие:", reply_markup=get_main_menu_keyboard(user_id))
    return MENU

# ----------------- Регистрация -----------------
async def reg_nick(update, context):
    text = update.message.text.strip()
    user_id = str(update.message.from_user.id)
    ensure_user(user_id)

    if is_cancel(text):
        await update.message.reply_text("Главное меню.", reply_markup=get_main_menu_keyboard(user_id))
        return MENU

    if not re.fullmatch(r"[A-Za-z0-9_]+", text):
        await update.message.reply_text("❌ Ник: только A-Z 0-9 _. Попробуй ещё раз:")
        return REG_NICK

    user = update.message.from_user
    user_data_store[user_id]["nick"] = text
    user_data_store[user_id]["username"] = user.username or ""
    user_data_store[user_id]["searching"] = True
    user_data_store[user_id]["verified"] = False
    user_data_store[user_id]["pending_verif"] = False
    save_players(user_data_store)

    await update.message.reply_text("Отлично! Выбери роль:", reply_markup=roles_keyboard)
    return REG_ROLE

async def reg_role(update, context):
    text = update.message.text.strip()
    user_id = str(update.message.from_user.id)

    if is_cancel(text):
        await update.message.reply_text("Главное меню.", reply_markup=get_main_menu_keyboard(user_id))
        return MENU

    if text == "❓ Что значит роль?":
        await update.message.reply_text(
            "💥 Fragger — основной убийца.\n"
            "🎯 IGL — лидер/стратег.\n"
            "🤝 Support — поддержка."
        )
        await update.message.reply_text("Выбери роль:", reply_markup=roles_keyboard)
        return REG_ROLE

    user_data_store[user_id]["role"] = text
    save_players(user_data_store)
    await update.message.reply_text("Выбери режим:", reply_markup=modes_keyboard)
    return REG_MODE

async def reg_mode(update, context):
    text = update.message.text.strip()
    user_id = str(update.message.from_user.id)

    if is_cancel(text):
        await update.message.reply_text("Главное меню.", reply_markup=get_main_menu_keyboard(user_id))
        return MENU

    user_data_store[user_id]["mode"] = text
    save_players(user_data_store)
    await update.message.reply_text("Выбери сервер:", reply_markup=servers_keyboard)
    return REG_SERVER

async def reg_server(update, context):
    text = update.message.text.strip()
    user_id = str(update.message.from_user.id)

    if is_cancel(text):
        await update.message.reply_text("Главное меню.", reply_markup=get_main_menu_keyboard(user_id))
        return MENU

    user_data_store[user_id]["server"] = text
    save_players(user_data_store)
    await update.message.reply_text("Описание (до 100) или «Пропустить»:", reply_markup=skip_keyboard)
    return REG_DESCRIPTION

async def reg_description(update, context):
    text = update.message.text.strip()
    user_id = str(update.message.from_user.id)

    if is_cancel(text):
        await update.message.reply_text("Главное меню.", reply_markup=get_main_menu_keyboard(user_id))
        return MENU

    desc = "" if text.lower() == "пропустить" else text
    if len(desc) > 100:
        await update.message.reply_text("⚠️ До 100 символов. Попробуй ещё раз:")
        return REG_DESCRIPTION

    user_data_store[user_id]["description"] = desc
    save_players(user_data_store)
    await update.message.reply_text("✅ Анкета создана!", reply_markup=get_main_menu_keyboard(user_id))
    return MENU

# ----------------- Профиль -----------------
async def show_profile(update, context):
    user_id = str(update.message.from_user.id)
    ensure_user(user_id)

    data = user_data_store.get(user_id)
    if not data or "nick" not in data:
        await update.message.reply_text("❌ Анкеты нет. Напиши /start", reply_markup=get_main_menu_keyboard(user_id))
        return MENU

    nick = data.get("nick", "—")
    role = data.get("role", "—")
    mode = data.get("mode", "—")
    server = data.get("server", "—")
    description = data.get("description", "—")

    username = data.get("username")
    telegram_display = f"@{username}" if username else "не указан"

    showing = data.get("searching", True)
    verified = data.get("verified", False)
    pending = data.get("pending_verif", False)

    verified_badge = "✅ Верифицирован" if verified else "❌ Не верифицирован"
    if pending and not verified:
        verified_badge = "🕒 На проверке модератора"

    show_badge = "👁️ Анкета показывается" if showing else "🚫 Анкета скрыта"

    stats_block = ""
    if data.get("nick"):
        stats = await fetch_fortnite_stats(data["nick"])
        if stats is None:
            stats_block = "📊 Стата: не удалось получить (Fortnite API)."
        elif isinstance(stats, dict) and "_error" in stats:
            code = stats["_error"]
            if code == 404:
                stats_block = "📊 Стата: ник не найден в Fortnite API."
            elif code == 403:
                stats_block = "📊 Стата: закрыта (403)."
            else:
                stats_block = f"📊 Стата: ошибка Fortnite API (код {code})."
        else:
            stats_block = format_stats_text(stats)

    profile_text = (
        "🎮 Мой профиль\n"
        "━━━━━━━━━━━━\n"
        f"👤 Ник: {nick}\n"
        f"💥 Роль: {role}\n"
        f"🕹 Режим: {mode}\n"
        f"🌍 Сервер: {server}\n"
        f"📝 Описание: {description}\n\n"
        "📱 Контакты (твои)\n"
        f"   🔗 Telegram: {telegram_display}\n\n"
        "⚙ Статус\n"
        f"   🛡 {verified_badge}\n"
        f"   {show_badge}"
    )

    if stats_block:
        profile_text += "\n\n📊 Статистика\n━━━━━━━━━━━━\n" + stats_block

    await update.message.reply_text(profile_text, reply_markup=get_profile_actions_keyboard(user_id))
    return MENU

# ----------------- Toggle показывать/скрыть -----------------
async def toggle_showing(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = str(update.message.from_user.id)
    ensure_user(user_id)

    current = user_data_store[user_id].get("searching", True)
    user_data_store[user_id]["searching"] = not current
    save_players(user_data_store)

    msg = "🚫 Ок, твоя анкета скрыта (не будет показываться)." if current else "👁️ Ок, твоя анкета показывается."
    await update.message.reply_text(msg, reply_markup=get_profile_actions_keyboard(user_id))
    return MENU

# ----------------- Меню -----------------
async def menu_handler(update, context):
    text = update.message.text
    user_id = str(update.message.from_user.id)
    ensure_user(user_id)

    if is_banned(user_id):
        reason = user_data_store[user_id].get("ban_reason", "")
        msg = "⛔ Вы забанены в боте."
        if reason:
            msg += f"\nПричина: {reason}"
        await update.message.reply_text(msg)
        return ConversationHandler.END

    if is_cancel(text):
        await update.message.reply_text("Главное меню:", reply_markup=get_main_menu_keyboard(user_id))
        return MENU

    if text == "🏠 Главное меню":
        await update.message.reply_text("Главное меню:", reply_markup=get_main_menu_keyboard(user_id))
        return MENU

    if text == "👤 Мой профиль":
        return await show_profile(update, context)

    # профильные кнопки
    if text == "✏️ Редактировать профиль":
        await update.message.reply_text("Что хочешь изменить?", reply_markup=edit_menu_keyboard)
        return CHOOSING_EDIT

    if text == "🔒 Запросить верификацию":
        return await verify_command(update, context)

    if text in ("👁️ Показывать анкету", "🚫 Не показывать анкету"):
        return await toggle_showing(update, context)

    if text == "🔍 Найти тимейта":
        await update.message.reply_text("Как будем искать?", reply_markup=find_start_keyboard)
        return FIND_START

    if text == "📁 Прочее":
        await update.message.reply_text("📁 Прочее:", reply_markup=other_menu_keyboard)
        return MENU

    # прочее
    if text == "📊 Стата игрока":
        await update.message.reply_text("Введи ник игрока (Fortnite), чей профиль есть в боте:", reply_markup=ReplyKeyboardMarkup([[KeyboardButton(CANCEL_TEXT)]], resize_keyboard=True))
        return STATS_NICK

    if text == "🚨 Пожаловаться на игрока":
        await update.message.reply_text("Введи НИК игрока (как в боте), на которого жалоба:", reply_markup=ReplyKeyboardMarkup([[KeyboardButton(CANCEL_TEXT)]], resize_keyboard=True))
        return REPORT_TARGET_NICK

    # кнопки после показа анкеты
    if text == "📩 Связаться":
        last_uid = context.user_data.get("last_found_uid")
        if not last_uid:
            await update.message.reply_text("❌ Сначала покажи анкету через поиск.", reply_markup=get_main_menu_keyboard(user_id))
            return MENU

        target = user_data_store.get(str(last_uid), {})
        uname = target.get("username") or ""
        if not uname:
            await update.message.reply_text(
                "⚠️ У игрока не указан @username в Telegram.\n"
                "Пусть он напишет тебе первым или спроси контакт в чате.",
                reply_markup=get_main_menu_keyboard(user_id)
            )
            return MENU

        link = f"https://t.me/{uname}"
        await update.message.reply_text(
            f"📩 Контакт тиммейта:\n@{uname}\n\nСсылка: {link}",
            reply_markup=get_main_menu_keyboard(user_id)
        )
        return MENU

    if text == "🔁 Следующая анкета":
        mode = context.user_data.get("last_mode")
        if mode == "random":
            return await random_show(update, context)
        # если фильтр — повторяем фильтр по сохранённым параметрам
        if mode == "filtered" and all(k in context.user_data for k in ("find_role", "find_mode", "find_server", "find_desc")):
            return await show_filtered_result(update, context)
        await update.message.reply_text("Сначала начни поиск.", reply_markup=get_main_menu_keyboard(user_id))
        return MENU

    if text == "🚨 Пожаловаться":
        last_uid = context.user_data.get("last_found_uid")
        if not last_uid:
            await update.message.reply_text("❌ Сначала покажи анкету через поиск.", reply_markup=get_main_menu_keyboard(user_id))
            return MENU
        context.user_data["report_target_uid"] = str(last_uid)
        await update.message.reply_text("🚨 Напиши причину жалобы (1 сообщением):", reply_markup=ReplyKeyboardMarkup([[KeyboardButton(CANCEL_TEXT)]], resize_keyboard=True))
        return REPORT_REASON

    await update.message.reply_text("Выбери действие из меню.", reply_markup=get_main_menu_keyboard(user_id))
    return MENU

# ----------------- Старт поиска -----------------
async def find_start_received(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text.strip()
    user_id = str(update.message.from_user.id)

    if is_cancel(text):
        await update.message.reply_text("Отмена. Главное меню.", reply_markup=get_main_menu_keyboard(user_id))
        return MENU

    if text == "🎲 Random":
        return await random_show(update, context)

    if text == "🎯 По фильтру":
        context.user_data["last_mode"] = "filtered"
        await update.message.reply_text("Выбери роль тиммейта:", reply_markup=roles_keyboard)
        return FIND_ROLE

    await update.message.reply_text("Выбери один вариант:", reply_markup=find_start_keyboard)
    return FIND_START

# ----------------- Поиск по фильтру -----------------
async def find_role_received(update, context):
    text = update.message.text.strip()
    user_id = str(update.message.from_user.id)

    if is_cancel(text):
        await update.message.reply_text("Отмена.", reply_markup=get_main_menu_keyboard(user_id))
        return MENU

    if text == "❓ Что значит роль?":
        await update.message.reply_text("💥 Fragger — убийца.\n🎯 IGL — лидер.\n🤝 Support — поддержка.")
        await update.message.reply_text("Выбери роль:", reply_markup=roles_keyboard)
        return FIND_ROLE

    context.user_data["find_role"] = text
    await update.message.reply_text("Выбери режим:", reply_markup=modes_keyboard)
    return FIND_MODE

async def find_mode_received(update, context):
    text = update.message.text.strip()
    user_id = str(update.message.from_user.id)

    if is_cancel(text):
        await update.message.reply_text("Отмена.", reply_markup=get_main_menu_keyboard(user_id))
        return MENU

    context.user_data["find_mode"] = text
    await update.message.reply_text("Выбери сервер:", reply_markup=servers_keyboard)
    return FIND_SERVER

async def find_server_received(update, context):
    text = update.message.text.strip()
    user_id = str(update.message.from_user.id)

    if is_cancel(text):
        await update.message.reply_text("Отмена.", reply_markup=get_main_menu_keyboard(user_id))
        return MENU

    context.user_data["find_server"] = text
    await update.message.reply_text("Ключевое слово в описании или 'Пропустить':", reply_markup=skip_keyboard)
    return FIND_DESC

async def find_desc_received(update, context):
    text = update.message.text.strip()
    user_id = str(update.message.from_user.id)

    if is_cancel(text):
        await update.message.reply_text("Отмена.", reply_markup=get_main_menu_keyboard(user_id))
        return MENU

    desc = "" if text.lower() == "пропустить" else text.lower()
    context.user_data["find_desc"] = desc
    return await show_filtered_result(update, context)

async def show_filtered_result(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = str(update.message.from_user.id)
    ensure_user(user_id)

    role = context.user_data.get("find_role")
    mode = context.user_data.get("find_mode")
    server = context.user_data.get("find_server")
    desc = context.user_data.get("find_desc", "")

    candidates = []
    for uid, data in user_data_store.items():
        if uid == user_id:
            continue
        if data.get("banned", False):
            continue
        if not data.get("searching", True):
            continue
        if "nick" not in data:
            continue

        score = 0
        if data.get("role") == role:
            score += 3
        if data.get("mode") == mode:
            score += 2
        if data.get("server") == server:
            score += 1
        dsc = (data.get("description", "") or "").lower()
        if desc and desc in dsc:
            score += 1

        if score > 0:
            candidates.append({
                "uid": uid,
                "username": data.get("username"),
                "profile": format_teammate_card(data),
                "score": score
            })

    if not candidates:
        await update.message.reply_text(
            "😔 Никого не нашли по твоим параметрам.\n"
            "Попробуй другие настройки или включи Random.",
            reply_markup=get_main_menu_keyboard(user_id)
        )
        return MENU

    candidates.sort(key=lambda x: x["score"], reverse=True)
    best = _pick_best_match(user_id, candidates)
    _mark_seen(user_id, best["uid"])

    context.user_data["last_mode"] = "filtered"
    context.user_data["last_found_uid"] = str(best["uid"])
    context.user_data["last_found_username"] = best.get("username")

    await update.message.reply_text("🎯 Найден игрок:\n\n" + best["profile"], reply_markup=after_search_keyboard)
    return MENU

# ----------------- Стата другого игрока -----------------
async def stats_nick_received(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text.strip()
    user_id = str(update.message.from_user.id)

    if is_cancel(text):
        await update.message.reply_text("Отмена.", reply_markup=get_main_menu_keyboard(user_id))
        return MENU

    nick = text
    target_data = None
    for uid, data in user_data_store.items():
        if data.get("nick") == nick and not data.get("banned", False):
            target_data = data
            break

    if not target_data:
        await update.message.reply_text("❌ Игрок с таким ником не найден. Попробуй ещё раз или «Отмена».")
        return STATS_NICK

    stats = await fetch_fortnite_stats(target_data.get("nick"))

    if stats is None:
        stats_text = "📊 Стата: не удалось получить."
    elif isinstance(stats, dict) and "_error" in stats:
        code = stats["_error"]
        if code == 404:
            stats_text = "📊 Стата: ник не найден."
        elif code == 403:
            stats_text = "📊 Стата: закрыта (403)."
        else:
            stats_text = f"📊 Стата: ошибка (код {code})."
    else:
        stats_text = format_stats_text(stats)

    await update.message.reply_text(stats_text, reply_markup=other_menu_keyboard)
    return MENU

# ----------------- Жалоба (по нику) -----------------
async def report_target_nick_received(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text.strip()
    user_id = str(update.message.from_user.id)

    if is_cancel(text):
        await update.message.reply_text("Отмена.", reply_markup=get_main_menu_keyboard(user_id))
        return MENU

    target_uid = None
    for uid, data in user_data_store.items():
        if data.get("nick") == text:
            target_uid = uid
            break

    if not target_uid:
        await update.message.reply_text("❌ Ник не найден в боте. Попробуй ещё раз или «Отмена».")
        return REPORT_TARGET_NICK

    context.user_data["report_target_uid"] = str(target_uid)
    await update.message.reply_text("🚨 Напиши причину жалобы (1 сообщением):", reply_markup=ReplyKeyboardMarkup([[KeyboardButton(CANCEL_TEXT)]], resize_keyboard=True))
    return REPORT_REASON

async def report_reason_received(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = str(update.message.from_user.id)
    ensure_user(user_id)

    if update.message.text and is_cancel(update.message.text):
        await update.message.reply_text("Отмена.", reply_markup=get_main_menu_keyboard(user_id))
        return MENU

    reason = (update.message.text or "").strip()
    if not reason:
        await update.message.reply_text("Напиши причину одним сообщением.")
        return REPORT_REASON

    target_uid = context.user_data.get("report_target_uid")
    if not target_uid or target_uid not in user_data_store:
        await update.message.reply_text("❌ Ошибка: цель не найдена.", reply_markup=get_main_menu_keyboard(user_id))
        return MENU

    user_data_store[target_uid].setdefault("reports", [])
    report = {"from": user_id, "reason": reason, "ts": int(time.time())}
    user_data_store[target_uid]["reports"].append(report)
    save_players(user_data_store)

    reporter = user_data_store.get(user_id, {})
    target = user_data_store.get(target_uid, {})
    text_admin = (
        "🚨 Жалоба\n\n"
        f"От: {reporter.get('nick','—')} (id:{user_id})\n"
        f"На: {target.get('nick','—')} (id:{target_uid})\n"
        f"Причина: {reason}\n"
    )
    kb = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("⛔ Бан", callback_data=f"b:ban:{target_uid}"),
            InlineKeyboardButton("✅ Вериф", callback_data=f"v:ok:{target_uid}"),
            InlineKeyboardButton("❌ Снять вериф", callback_data=f"v:off:{target_uid}")
        ]
    ])
    try:
        await context.bot.send_message(chat_id=ADMIN_ID, text=text_admin, reply_markup=kb)
    except Exception:
        pass

    await update.message.reply_text("✅ Жалоба отправлена модератору.", reply_markup=get_main_menu_keyboard(user_id))
    return MENU

# ----------------- Верификация: заявка -----------------
async def verify_command(update, context):
    user_id = str(update.message.from_user.id)
    ensure_user(user_id)

    if "nick" not in user_data_store[user_id]:
        await update.message.reply_text("Сначала создай анкету через /start.", reply_markup=get_main_menu_keyboard(user_id))
        return MENU

    if user_data_store[user_id].get("pending_verif"):
        await update.message.reply_text("🕒 Твоя заявка уже в очереди. Жди модератора.", reply_markup=other_menu_keyboard)
        return MENU

    await update.message.reply_text(
        "🔒 Верификация\n\n"
        "Пришли СКРИН где видно ник в Fortnite, или ссылку (tracker.gg и т.п.).\n"
        "Отмена: «❌ Отмена» или /cancel.",
        reply_markup=ReplyKeyboardMarkup([[KeyboardButton(CANCEL_TEXT)]], resize_keyboard=True)
    )
    return VERIFY_UPLOAD

async def verify_upload(update, context):
    user = update.message.from_user
    user_id = str(user.id)
    ensure_user(user_id)

    if update.message.text and is_cancel(update.message.text):
        await update.message.reply_text("Отмена.", reply_markup=other_menu_keyboard)
        return MENU

    proof = {"type": None, "value": None}
    if update.message.photo:
        proof["type"] = "photo"
        proof["value"] = update.message.photo[-1].file_id
    elif update.message.document:
        proof["type"] = "document"
        proof["value"] = update.message.document.file_id
    elif update.message.text:
        proof["type"] = "text"
        proof["value"] = update.message.text.strip()
    else:
        await update.message.reply_text("Отправь фото/документ или текст/ссылку.")
        return VERIFY_UPLOAD

    user_data_store[user_id]["pending_verif"] = True
    user_data_store[user_id]["verif_proof"] = proof
    save_players(user_data_store)

    nick = user_data_store[user_id].get("nick", "—")
    tg_username = user.username or "—"

    caption = (
        "🆕 Заявка на верификацию\n\n"
        f"👤 Telegram: @{tg_username}\n"
        f"🆔 ID: {user_id}\n"
        f"🎮 Ник: {nick}\n"
    )

    kb = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("✅ Верифицировать", callback_data=f"v:ok:{user_id}"),
            InlineKeyboardButton("❌ Отказать", callback_data=f"v:no:{user_id}")
        ],
        [InlineKeyboardButton("⛔ Бан", callback_data=f"b:ban:{user_id}")]
    ])

    try:
        if proof["type"] == "photo":
            await context.bot.send_photo(chat_id=ADMIN_ID, photo=proof["value"], caption=caption, reply_markup=kb)
        elif proof["type"] == "document":
            await context.bot.send_document(chat_id=ADMIN_ID, document=proof["value"], caption=caption, reply_markup=kb)
        else:
            await context.bot.send_message(chat_id=ADMIN_ID, text=caption + "\n📝 Пруф:\n" + proof["value"], reply_markup=kb)
    except Exception:
        pass

    await update.message.reply_text("✅ Заявка отправлена. Жди решения модератора.", reply_markup=other_menu_keyboard)
    return MENU

# ----------------- Admin: панель + команды -----------------
def admin_panel_kb():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("👥 Пользователи", callback_data="admin:users:0")],
        [InlineKeyboardButton("🕒 Очередь вериф", callback_data="admin:queue:0")],
        [InlineKeyboardButton("📊 Статистика", callback_data="admin:stats")],
        [InlineKeyboardButton("📤 Export users.csv", callback_data="admin:export")],
    ])

USERS_PAGE_SIZE = 12

def _sorted_user_ids():
    ids = list(user_data_store.keys())
    ids.sort(key=lambda x: int(x))
    return ids

def _users_page_text(page: int):
    ids = _sorted_user_ids()
    total = len(ids)
    max_page = max(0, (total - 1) // USERS_PAGE_SIZE)
    page = max(0, min(page, max_page))

    start = page * USERS_PAGE_SIZE
    end = start + USERS_PAGE_SIZE
    chunk = ids[start:end]

    lines = []
    for i, uid in enumerate(chunk, start=start + 1):
        d = user_data_store.get(uid, {})
        nick = d.get("nick", "—")
        username = d.get("username")
        tg = f"@{username}" if username else "—"
        verified = "✅" if d.get("verified", False) else "❌"
        pending = "🕒" if d.get("pending_verif", False) else ""
        showing = "👁️" if d.get("searching", True) else "🚫"
        banned = "⛔" if d.get("banned", False) else ""
        lines.append(f"{i}. {nick} | {tg} | id:{uid} | {verified}{pending} | {showing}{banned}")

    text = (
        f"👮‍♂️ Пользователи: {total}\n"
        f"Страница {page+1}/{max_page+1}\n\n" +
        ("\n".join(lines) if lines else "Пока нет пользователей.")
    )

    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton("⬅️", callback_data=f"admin:users:{page-1}"))
    nav.append(InlineKeyboardButton("🔄", callback_data=f"admin:users:{page}"))
    if page < max_page:
        nav.append(InlineKeyboardButton("➡️", callback_data=f"admin:users:{page+1}"))
    back = [InlineKeyboardButton("↩️ Админка", callback_data="admin:home")]
    return text, InlineKeyboardMarkup([nav, back])

def _queue_items():
    ids = _sorted_user_ids()
    return [uid for uid in ids if user_data_store.get(uid, {}).get("pending_verif")]

def _queue_page_text(page: int):
    pend = _queue_items()
    total = len(pend)
    max_page = max(0, (total - 1) // USERS_PAGE_SIZE)
    page = max(0, min(page, max_page))

    start = page * USERS_PAGE_SIZE
    end = start + USERS_PAGE_SIZE
    chunk = pend[start:end]

    lines = []
    for i, uid in enumerate(chunk, start=start + 1):
        d = user_data_store.get(uid, {})
        nick = d.get("nick", "—")
        username = d.get("username")
        tg = f"@{username}" if username else "—"
        lines.append(f"{i}. {nick} | {tg} | id:{uid}")

    text = (
        f"🕒 Очередь верификации: {total}\n"
        f"Страница {page+1}/{max_page+1}\n\n" +
        ("\n".join(lines) if lines else "Очередь пуста.")
    )

    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton("⬅️", callback_data=f"admin:queue:{page-1}"))
    nav.append(InlineKeyboardButton("🔄", callback_data=f"admin:queue:{page}"))
    if page < max_page:
        nav.append(InlineKeyboardButton("➡️", callback_data=f"admin:queue:{page+1}"))
    back = [InlineKeyboardButton("↩️ Админка", callback_data="admin:home")]

    rows = [nav]
    if chunk:
        first = chunk[0]
        rows.append([
            InlineKeyboardButton(f"✅ Вериф {first}", callback_data=f"v:ok:{first}"),
            InlineKeyboardButton(f"❌ Отказ {first}", callback_data=f"v:no:{first}"),
            InlineKeyboardButton(f"⛔ Бан {first}", callback_data=f"b:ban:{first}")
        ])
    rows.append(back)
    return text, InlineKeyboardMarkup(rows)

def _stats_text():
    ids = list(user_data_store.keys())
    total = len(ids)
    showing = sum(1 for uid in ids if user_data_store.get(uid, {}).get("searching", True) and not user_data_store.get(uid, {}).get("banned", False))
    verified = sum(1 for uid in ids if user_data_store.get(uid, {}).get("verified", False))
    pending = sum(1 for uid in ids if user_data_store.get(uid, {}).get("pending_verif", False))
    banned = sum(1 for uid in ids if user_data_store.get(uid, {}).get("banned", False))
    return (
        "📊 Статистика бота\n"
        f"👥 Всего анкет: {total}\n"
        f"👁️ Показываются: {showing}\n"
        f"✅ Верифицировано: {verified}\n"
        f"🕒 В очереди: {pending}\n"
        f"⛔ Забанено: {banned}\n"
    )

async def admin_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    await update.message.reply_text("👮‍♂️ Админ-панель:", reply_markup=admin_panel_kb())

async def users_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    text, kb = _users_page_text(0)
    await update.message.reply_text(text, reply_markup=kb)

async def export_users_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    await _send_export_csv(update, context)

async def verif_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    if not context.args:
        await update.message.reply_text("Использование: /verif <user_id>")
        return
    uid = str(context.args[0]).strip()
    if uid not in user_data_store:
        await update.message.reply_text("❌ Пользователь не найден.")
        return
    ensure_user(uid)
    user_data_store[uid]["verified"] = True
    user_data_store[uid]["pending_verif"] = False
    save_players(user_data_store)
    await update.message.reply_text(f"✅ Вериф выдан: {uid}")
    try:
        await context.bot.send_message(chat_id=int(uid), text="✅ Ты верифицирован модератором.")
    except Exception:
        pass

async def unverif_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    if not context.args:
        await update.message.reply_text("Использование: /unverif <user_id> [причина]")
        return
    uid = str(context.args[0]).strip()
    reason = " ".join(context.args[1:]).strip()
    if uid not in user_data_store:
        await update.message.reply_text("❌ Пользователь не найден.")
        return
    ensure_user(uid)
    user_data_store[uid]["verified"] = False
    user_data_store[uid]["pending_verif"] = False
    save_players(user_data_store)
    await update.message.reply_text(f"❌ Вериф снят: {uid}")
    try:
        msg = "❌ У тебя снята верификация модератором."
        if reason:
            msg += f"\nПричина: {reason}"
        await context.bot.send_message(chat_id=int(uid), text=msg)
    except Exception:
        pass

async def ban_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    if not context.args:
        await update.message.reply_text("Использование: /ban <user_id> [причина]")
        return
    uid = str(context.args[0]).strip()
    reason = " ".join(context.args[1:]).strip()
    if uid not in user_data_store:
        await update.message.reply_text("❌ Пользователь не найден.")
        return
    ensure_user(uid)
    user_data_store[uid]["banned"] = True
    user_data_store[uid]["ban_reason"] = reason
    user_data_store[uid]["searching"] = False
    save_players(user_data_store)
    await update.message.reply_text(f"⛔ Забанен: {uid}")
    try:
        msg = "⛔ Ты забанен в боте."
        if reason:
            msg += f"\nПричина: {reason}"
        await context.bot.send_message(chat_id=int(uid), text=msg)
    except Exception:
        pass

async def unban_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    if not context.args:
        await update.message.reply_text("Использование: /unban <user_id>")
        return
    uid = str(context.args[0]).strip()
    if uid not in user_data_store:
        await update.message.reply_text("❌ Пользователь не найден.")
        return
    ensure_user(uid)
    user_data_store[uid]["banned"] = False
    user_data_store[uid]["ban_reason"] = ""
    save_players(user_data_store)
    await update.message.reply_text(f"✅ Разбанен: {uid}")
    try:
        await context.bot.send_message(chat_id=int(uid), text="✅ Тебя разбанили. Можешь пользоваться ботом.")
    except Exception:
        pass

async def _send_export_csv(update: Update, context: ContextTypes.DEFAULT_TYPE):
    filename = "users.csv"
    ids = _sorted_user_ids()

    with open(filename, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["user_id", "nick", "username", "verified", "pending_verif", "showing", "banned", "ban_reason"])
        for uid in ids:
            d = user_data_store.get(uid, {})
            w.writerow([
                uid,
                d.get("nick", ""),
                d.get("username", ""),
                int(bool(d.get("verified", False))),
                int(bool(d.get("pending_verif", False))),
                int(bool(d.get("searching", True))),
                int(bool(d.get("banned", False))),
                d.get("ban_reason", ""),
            ])

    try:
        await update.message.reply_document(document=open(filename, "rb"), filename=filename, caption="📤 Export users.csv")
    except Exception:
        await update.message.reply_text("❌ Не удалось отправить файл.")
    finally:
        try:
            os.remove(filename)
        except Exception:
            pass

# ----------------- Admin callbacks -----------------
async def admin_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    if not q:
        return
    if not is_admin(q.from_user.id):
        await q.answer("Нет доступа", show_alert=True)
        return

    data = q.data or ""
    await q.answer()

    if data == "admin:home":
        await q.edit_message_text("👮‍♂️ Админ-панель:", reply_markup=admin_panel_kb())
        return

    if data.startswith("admin:users:"):
        page = int(data.split(":")[-1])
        text, kb = _users_page_text(page)
        await q.edit_message_text(text, reply_markup=kb)
        return

    if data.startswith("admin:queue:"):
        page = int(data.split(":")[-1])
        text, kb = _queue_page_text(page)
        await q.edit_message_text(text, reply_markup=kb)
        return

    if data == "admin:stats":
        text = _stats_text()
        await q.edit_message_text(text, reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("↩️ Админка", callback_data="admin:home")]]))
        return

    if data == "admin:export":
        try:
            dummy_update = Update(update.update_id, message=q.message)
            await _send_export_csv(dummy_update, context)
        except Exception:
            await q.message.reply_text("❌ Ошибка экспорта.")
        return

# ----------------- Inline actions -----------------
async def inline_actions_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    if not q:
        return
    if not is_admin(q.from_user.id):
        await q.answer("Нет доступа", show_alert=True)
        return

    data = q.data or ""
    parts = data.split(":")
    await q.answer()

    # v:ok:<uid>  v:no:<uid>  v:off:<uid>
    if len(parts) == 3 and parts[0] == "v":
        action, uid = parts[1], parts[2]
        if uid not in user_data_store:
            await q.message.reply_text("❌ Пользователь не найден.")
            return
        ensure_user(uid)

        if action == "ok":
            user_data_store[uid]["verified"] = True
            user_data_store[uid]["pending_verif"] = False
            save_players(user_data_store)
            await q.message.reply_text(f"✅ Вериф выдан {uid}")
            try:
                await context.bot.send_message(chat_id=int(uid), text="✅ Ты верифицирован модератором.")
            except Exception:
                pass
            return

        if action == "no":
            user_data_store[uid]["verified"] = False
            user_data_store[uid]["pending_verif"] = False
            save_players(user_data_store)
            await q.message.reply_text(f"❌ Отказано в вериф {uid}")
            try:
                await context.bot.send_message(chat_id=int(uid), text="❌ Верификация отклонена модератором.")
            except Exception:
                pass
            return

        if action == "off":
            user_data_store[uid]["verified"] = False
            save_players(user_data_store)
            await q.message.reply_text(f"❌ Вериф снят {uid}")
            try:
                await context.bot.send_message(chat_id=int(uid), text="❌ У тебя снята верификация модератором.")
            except Exception:
                pass
            return

    # b:ban:<uid>
    if len(parts) == 3 and parts[0] == "b" and parts[1] == "ban":
        uid = parts[2]
        if uid not in user_data_store:
            await q.message.reply_text("❌ Пользователь не найден.")
            return
        ensure_user(uid)
        user_data_store[uid]["banned"] = True
        user_data_store[uid]["searching"] = False
        save_players(user_data_store)
        await q.message.reply_text(f"⛔ Забанен {uid}")
        try:
            await context.bot.send_message(chat_id=int(uid), text="⛔ Ты забанен в боте.")
        except Exception:
            pass
        return

# ----------------- /cancel -----------------
async def cancel(update, context):
    user_id = str(update.message.from_user.id)
    await update.message.reply_text("Отмена. Главное меню.", reply_markup=get_main_menu_keyboard(user_id))
    return MENU

# ----------------- MAIN -----------------
def main():
    application = ApplicationBuilder().token(BOT_TOKEN).build()

    conv_handler = ConversationHandler(
        entry_points=[
            CommandHandler("start", start),
            CommandHandler("verify", verify_command),
        ],
        states={
            REG_NICK: [MessageHandler(filters.TEXT & ~filters.COMMAND, reg_nick)],
            REG_ROLE: [MessageHandler(filters.TEXT & ~filters.COMMAND, reg_role)],
            REG_MODE: [MessageHandler(filters.TEXT & ~filters.COMMAND, reg_mode)],
            REG_SERVER: [MessageHandler(filters.TEXT & ~filters.COMMAND, reg_server)],
            REG_DESCRIPTION: [MessageHandler(filters.TEXT & ~filters.COMMAND, reg_description)],

            MENU: [MessageHandler(filters.TEXT & ~filters.COMMAND, menu_handler)],

            CHOOSING_EDIT: [MessageHandler(filters.TEXT & ~filters.COMMAND, choosing_edit)],
            EDIT_NICK: [MessageHandler(filters.TEXT & ~filters.COMMAND, edit_nick)],
            EDIT_ROLE: [MessageHandler(filters.TEXT & ~filters.COMMAND, edit_role)],
            EDIT_MODE: [MessageHandler(filters.TEXT & ~filters.COMMAND, edit_mode)],
            EDIT_SERVER: [MessageHandler(filters.TEXT & ~filters.COMMAND, edit_server)],
            EDIT_DESCRIPTION: [MessageHandler(filters.TEXT & ~filters.COMMAND, edit_description)],

            FIND_START: [MessageHandler(filters.TEXT & ~filters.COMMAND, find_start_received)],
            FIND_ROLE: [MessageHandler(filters.TEXT & ~filters.COMMAND, find_role_received)],
            FIND_MODE: [MessageHandler(filters.TEXT & ~filters.COMMAND, find_mode_received)],
            FIND_SERVER: [MessageHandler(filters.TEXT & ~filters.COMMAND, find_server_received)],
            FIND_DESC: [MessageHandler(filters.TEXT & ~filters.COMMAND, find_desc_received)],

            VERIFY_UPLOAD: [MessageHandler(filters.ALL & ~filters.COMMAND, verify_upload)],

            STATS_NICK: [MessageHandler(filters.TEXT & ~filters.COMMAND, stats_nick_received)],

            REPORT_TARGET_NICK: [MessageHandler(filters.TEXT & ~filters.COMMAND, report_target_nick_received)],
            REPORT_REASON: [MessageHandler(filters.TEXT & ~filters.COMMAND, report_reason_received)],
        },
        fallbacks=[CommandHandler("cancel", cancel)],
        allow_reentry=True,
    )

    application.add_handler(conv_handler)

    application.add_handler(CommandHandler("admin", admin_command))
    application.add_handler(CommandHandler("users", users_command))
    application.add_handler(CommandHandler("export_users", export_users_command))
    application.add_handler(CommandHandler("verif", verif_command))
    application.add_handler(CommandHandler("unverif", unverif_command))
    application.add_handler(CommandHandler("ban", ban_command))
    application.add_handler(CommandHandler("unban", unban_command))
    application.add_handler(CommandHandler("api_help", api_help))

    application.add_handler(CallbackQueryHandler(admin_callback, pattern=r"^admin:"))
    application.add_handler(CallbackQueryHandler(inline_actions_callback, pattern=r"^(v:|b:)"))

    print("Бот запущен")
    application.run_polling()

# ----------------- Редактирование (функции) -----------------
async def choosing_edit(update, context):
    text = update.message.text.strip()
    user_id = str(update.message.from_user.id)

    if is_cancel(text):
        await update.message.reply_text("Главное меню:", reply_markup=get_main_menu_keyboard(user_id))
        return MENU

    if text == "Изменить ник":
        await update.message.reply_text("Новый ник (A-Z 0-9 _):", reply_markup=ReplyKeyboardMarkup([[KeyboardButton(CANCEL_TEXT)]], resize_keyboard=True))
        return EDIT_NICK
    if text == "Изменить роль":
        await update.message.reply_text("Новая роль:", reply_markup=roles_keyboard)
        return EDIT_ROLE
    if text == "Изменить режим":
        await update.message.reply_text("Новый режим:", reply_markup=modes_keyboard)
        return EDIT_MODE
    if text == "Изменить сервер":
        await update.message.reply_text("Новый сервер:", reply_markup=servers_keyboard)
        return EDIT_SERVER
    if text == "Изменить описание":
        await update.message.reply_text("Новое описание (до 100) или 'Пропустить':", reply_markup=skip_keyboard)
        return EDIT_DESCRIPTION
    if text == "Назад в меню":
        await update.message.reply_text("Меню:", reply_markup=get_main_menu_keyboard(user_id))
        return MENU

    await update.message.reply_text("Выбери пункт из меню.", reply_markup=edit_menu_keyboard)
    return CHOOSING_EDIT

async def edit_nick(update, context):
    text = update.message.text.strip()
    user_id = str(update.message.from_user.id)

    if is_cancel(text):
        await update.message.reply_text("Отмена.", reply_markup=get_main_menu_keyboard(user_id))
        return MENU

    if not re.fullmatch(r"[A-Za-z0-9_]+", text):
        await update.message.reply_text("❌ Только A-Z 0-9 _. Попробуй ещё раз:")
        return EDIT_NICK

    user_data_store[user_id]["nick"] = text
    save_players(user_data_store)
    await update.message.reply_text("✅ Ник обновлён!", reply_markup=get_profile_actions_keyboard(user_id))
    return MENU

async def edit_role(update, context):
    text = update.message.text.strip()
    user_id = str(update.message.from_user.id)

    if is_cancel(text):
        await update.message.reply_text("Отмена.", reply_markup=get_profile_actions_keyboard(user_id))
        return MENU

    if text == "❓ Что значит роль?":
        await update.message.reply_text("💥 Fragger — убийца.\n🎯 IGL — лидер.\n🤝 Support — поддержка.")
        await update.message.reply_text("Выбери роль:", reply_markup=roles_keyboard)
        return EDIT_ROLE

    user_data_store[user_id]["role"] = text
    save_players(user_data_store)
    await update.message.reply_text("✅ Роль обновлена!", reply_markup=get_profile_actions_keyboard(user_id))
    return MENU

async def edit_mode(update, context):
    text = update.message.text.strip()
    user_id = str(update.message.from_user.id)

    if is_cancel(text):
        await update.message.reply_text("Отмена.", reply_markup=get_profile_actions_keyboard(user_id))
        return MENU

    user_data_store[user_id]["mode"] = text
    save_players(user_data_store)
    await update.message.reply_text("✅ Режим обновлён!", reply_markup=get_profile_actions_keyboard(user_id))
    return MENU

async def edit_server(update, context):
    text = update.message.text.strip()
    user_id = str(update.message.from_user.id)

    if is_cancel(text):
        await update.message.reply_text("Отмена.", reply_markup=get_profile_actions_keyboard(user_id))
        return MENU

    user_data_store[user_id]["server"] = text
    save_players(user_data_store)
    await update.message.reply_text("✅ Сервер обновлён!", reply_markup=get_profile_actions_keyboard(user_id))
    return MENU

async def edit_description(update, context):
    text = update.message.text.strip()
    user_id = str(update.message.from_user.id)

    if is_cancel(text):
        await update.message.reply_text("Отмена.", reply_markup=get_profile_actions_keyboard(user_id))
        return MENU

    desc = user_data_store[user_id].get("description", "") if text.lower() == "пропустить" else text
    if len(desc) > 100:
        await update.message.reply_text("⚠️ До 100 символов. Попробуй ещё раз:")
        return EDIT_DESCRIPTION

    user_data_store[user_id]["description"] = desc
    save_players(user_data_store)
    await update.message.reply_text("✅ Описание обновлено!", reply_markup=get_profile_actions_keyboard(user_id))
    return MENU

if __name__ == "__main__":
    main()
