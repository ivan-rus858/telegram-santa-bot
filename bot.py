"""Telegram-бот для случайного разбиения участников на пары."""

import json
import logging
import os
import random
import re
from pathlib import Path
from tempfile import NamedTemporaryFile

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import BadRequest, Forbidden
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, ContextTypes, MessageHandler, filters


STORAGE_DIR = Path(os.getenv("RAILWAY_VOLUME_MOUNT_PATH", "."))
STORAGE_DIR.mkdir(parents=True, exist_ok=True)
DATA_FILE = STORAGE_DIR / "participants.json"
ADMINS_FILE = STORAGE_DIR / "admins.json"
PAIRS_FILE = STORAGE_DIR / "pairs.json"
ASSIGNMENTS_FILE = STORAGE_DIR / "assignments.json"
CONFIG_FILE = STORAGE_DIR / "bot_config.json"
ADMIN_PAGE_SIZE = 5
GIFT_PHRASES = [
    "🎁 Твоя тайная миссия — подарить подарок игроку {recipient}",
    "🍀 Твой счастливчик — {recipient}",
    "🎄 Тебе выпал игрок: {recipient}",
    "🛍️ Пора готовить подарок для {recipient}",
    "🎯 Твоя цель найдена: {recipient}",
    "🧝 Эльфы назначили тебе {recipient}",
    "🤫 Секретное задание — порадовать {recipient}",
    "🎁 Твой получатель подарка — {recipient}",
    "🔔 Колокольчики подсказали: даришь {recipient}",
    "✨ Твоя праздничная пара — {recipient}",
    "🔐 Твой секретный получатель: {recipient}",
    "📦 Подарок отправится к игроку {recipient}",
    "💡 Тебе нужно удивить {recipient}",
    "📜 Волшебный список выбрал: {recipient}",
    "🎄 Твой рождественский адресат — {recipient}",
    "🎨 Пора включать фантазию для {recipient}",
    "🧝 Эльфы шепнули имя: {recipient}",
    "🏆 Сегодня ты главный даритель для {recipient}",
    "🗺️ Подарочный маршрут построен: к {recipient}",
    "🎁 Твой подарок ждёт встречи с {recipient}",
    "🤫 Секрет раскрыт только для тебя: {recipient}",
    "❤️ В этом году ты радуешь {recipient}",
    "🎀 Твой праздничный сюрприз получит {recipient}",
    "✨ Мишура указала на игрока: {recipient}",
    "😊 Твоя задача — подарить радость {recipient}",
    "🎲 Подарочная судьба отправила тебя к {recipient}",
    "🤐 Только тсс… ты даришь подарок игроку {recipient}",
    "🎅 Санта доверяет тебе подарок для {recipient}",
    "🚀 Миссия начинается. Подарок получит {recipient}",
    "🎁 Пора тайно порадовать {recipient}",
]
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")


def load_env_file() -> None:
    """Загружает простые KEY=VALUE настройки из локального .env."""
    env_file = Path(__file__).with_name(".env")
    if not env_file.exists():
        return
    for line in env_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


USERNAME_PATTERN = r"[A-Za-z0-9_]{3,32}"
LEGACY_PLAYER_ROW = re.compile(
    rf"@?({USERNAME_PATTERN})\s+дарит\s+(.+?),\s*@?({USERNAME_PATTERN})",
    re.IGNORECASE,
)


def username_key(value: str) -> str:
    username = value.strip().removeprefix("@")
    return username.casefold() if re.fullmatch(USERNAME_PATTERN, username) else ""


def stored_username(person: object) -> str:
    if isinstance(person, dict) and isinstance(person.get("username"), str):
        return username_key(person["username"])
    return ""


def legacy_username_match(value: str) -> re.Match | None:
    return LEGACY_PLAYER_ROW.fullmatch(value.strip().rstrip("\\").rstrip())


def legacy_player_row(person: dict[str, str]) -> list[dict[str, str]]:
    # Старые импорты разбивали всю строку «кто кому дарит» по первой запятой.
    match = legacy_username_match(person["username"])
    if not match:
        return []
    giver, recipient_name, recipient = match.groups()
    giver_name = re.sub(r"^\s*🎁?\s*\d+\.\s*", "", person["nickname"]).strip()
    return [
        {"nickname": giver_name or giver, "username": "@" + giver},
        {"nickname": recipient_name.strip() or recipient, "username": "@" + recipient},
    ]


def load_participants() -> list[dict[str, str]]:
    if not DATA_FILE.exists():
        return []
    try:
        data = json.loads(DATA_FILE.read_text(encoding="utf-8"))
        if not isinstance(data, list):
            return []
        players = {}
        legacy_players = []
        for person in data:
            if not isinstance(person, dict) or not all(
                isinstance(person.get(field), str) for field in ("username", "nickname")
            ):
                continue
            username = username_key(person["username"])
            if username:
                players.setdefault(username, {**person, "username": person["username"].strip()})
            else:
                legacy_players.extend(legacy_player_row(person))
        for person in legacy_players:
            players.setdefault(username_key(person["username"]), person)
        return list(players.values())
    except (OSError, json.JSONDecodeError):
        logging.exception("Не удалось прочитать %s", DATA_FILE)
        return []


def write_player_data(path: Path, data: list) -> None:
    temp_path = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as tmp:
            temp_path = Path(tmp.name)
            json.dump(data, tmp, ensure_ascii=False, indent=2)
        temp_path.replace(path)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def save_participants(participants: list[dict[str, str]]) -> None:
    write_player_data(DATA_FILE, participants)


def load_admins() -> list[str]:
    if not ADMINS_FILE.exists():
        return []
    try:
        data = json.loads(ADMINS_FILE.read_text(encoding="utf-8"))
        return [str(x).lstrip("@").casefold() for x in data]
    except (OSError, json.JSONDecodeError):
        return []


def save_admins(admins: list[str]) -> None:
    ADMINS_FILE.write_text(json.dumps(sorted(set(admins)), ensure_ascii=False, indent=2), encoding="utf-8")


def load_pairs() -> list[list[dict[str, str]]]:
    if not PAIRS_FILE.exists():
        return []
    try:
        data = json.loads(PAIRS_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, json.JSONDecodeError):
        return []


def save_pairs(pairs: list[list[dict[str, str]]]) -> None:
    write_player_data(PAIRS_FILE, pairs)


def load_assignments() -> list[dict[str, dict[str, str]]]:
    if not ASSIGNMENTS_FILE.exists():
        return []
    try:
        data = json.loads(ASSIGNMENTS_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, json.JSONDecodeError):
        return []


def save_assignments(assignments: list[dict[str, dict[str, str]]]) -> None:
    write_player_data(ASSIGNMENTS_FILE, assignments)


def active_assignments(participants: list[dict[str, str]]) -> list[dict[str, dict[str, str]]]:
    players = {username_key(person["username"]): person for person in participants}
    active = []
    for assignment in load_assignments():
        if not isinstance(assignment, dict):
            continue
        giver = players.get(stored_username(assignment.get("giver")))
        recipient = players.get(stored_username(assignment.get("recipient")))
        if giver and recipient and giver != recipient:
            active.append({**assignment, "giver": giver, "recipient": recipient})
    return active


def assignment_text(assignments: list[dict[str, dict[str, str]]]) -> str:
    if not assignments:
        return "📭 Назначения ещё не созданы."
    return "\n".join(f"🎁 {i}. {display(a['giver'])} дарит {display(a['recipient'])}" for i, a in enumerate(assignments, 1))


def assignment_overview(participants: list[dict[str, str]]) -> str:
    assignments = active_assignments(participants)
    outgoing = {username_key(a["giver"]["username"]): a["recipient"] for a in assignments}
    incoming = {username_key(a["recipient"]["username"]): a["giver"] for a in assignments}
    rows = []
    for player in participants:
        username = username_key(player["username"])
        recipient = outgoing.get(username)
        giver = incoming.get(username)
        rows.append(
            f"👤 {display(player)}\n"
            f"🎁 Кому дарит: {display(recipient) if recipient else 'не назначено'}\n"
            f"📥 Кто дарит: {display(giver) if giver else 'не назначено'}"
        )
    return "\n\n".join(rows) if rows else "📭 Список игроков пуст."


async def send_long_message(send, text: str) -> None:
    """Telegram ограничивает одно сообщение 4096 символами."""
    limit = 2000
    while text:
        if len(text) <= limit:
            await send(text)
            break
        cut = text.rfind("\n\n", 0, limit)
        if cut < 1:
            cut = text.rfind("\n", 0, limit)
        if cut < 1:
            cut = limit
        await send(text[:cut])
        text = text[cut:].lstrip()


def create_assignments(participants: list[dict[str, str]]) -> list[dict[str, dict[str, str]]]:
    """Сохраняет ручные назначения и случайно распределяет остальных без самоподарков."""
    valid_fixed = active_assignments(participants)
    fixed_givers = {a["giver"]["username"].lstrip("@").casefold() for a in valid_fixed}
    fixed_recipients = {a["recipient"]["username"].lstrip("@").casefold() for a in valid_fixed}
    free_givers = [p for p in participants if p["username"].lstrip("@").casefold() not in fixed_givers]
    free_recipients = [p for p in participants if p["username"].lstrip("@").casefold() not in fixed_recipients]
    for _ in range(1000):
        random.shuffle(free_recipients)
        if all(g["username"].lstrip("@").casefold() != r["username"].lstrip("@").casefold() for g, r in zip(free_givers, free_recipients)):
            generated = valid_fixed + [{"giver": g, "recipient": r} for g, r in zip(free_givers, free_recipients)]
            save_assignments(generated)
            return generated
    raise ValueError("Не удалось составить пары без самоподарка. Добавьте больше участников или измените ручное назначение.")


def load_config() -> dict:
    if not CONFIG_FILE.exists():
        return {}
    try:
        return json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def save_config(config: dict) -> None:
    CONFIG_FILE.write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")


def allowed_thread(update: Update) -> bool:
    config = load_config()
    if not config.get("chat_id"):
        return True
    chat = update.effective_chat
    message = update.effective_message
    if chat and chat.type == "private":
        return True
    return bool(chat and message and chat.id == config["chat_id"] and getattr(message, "message_thread_id", None) == config.get("thread_id"))


def pairs_text(pairs: list[list[dict[str, str]]]) -> str:
    if not pairs:
        return "📭 Пары ещё не составлены. Нажми «🎲 Составить пары»."
    return "\n".join(
        f"🎁 {i}. {display(pair[0])} ↔ {display(pair[1])}"
        for i, pair in enumerate(pairs, 1)
        if len(pair) == 2
    )


def players_keyboard(page: int, remove_mode: bool = False) -> tuple[str, InlineKeyboardMarkup]:
    participants = load_participants()
    total_pages = max(1, (len(participants) + ADMIN_PAGE_SIZE - 1) // ADMIN_PAGE_SIZE)
    page = max(0, min(page, total_pages - 1))
    start = page * ADMIN_PAGE_SIZE
    current = participants[start:start + ADMIN_PAGE_SIZE]
    title = "🗑 Выбери участника для удаления:" if remove_mode else "👥 Список игроков:"
    text = title + f"\nСтраница {page + 1}/{total_pages}\n\n"
    text += "\n".join(f"{start + i + 1}. {display(p)}" for i, p in enumerate(current)) or "список пуст"
    keyboard = []
    if remove_mode:
        keyboard += [[InlineKeyboardButton(f"🗑 {p['nickname']} (@{p['username'].lstrip('@')})", callback_data=f"admin_remove_user:{p['username'].lstrip('@')}")] for p in current]
    navigation = []
    if page > 0:
        navigation.append(InlineKeyboardButton("⬆️ Вверх", callback_data=f"admin_players_page:{page - 1}:{int(remove_mode)}"))
    if page < total_pages - 1:
        navigation.append(InlineKeyboardButton("⬇️ Вниз", callback_data=f"admin_players_page:{page + 1}:{int(remove_mode)}"))
    if navigation:
        keyboard.append(navigation)
    keyboard.append([InlineKeyboardButton("🔙 В админ-меню", callback_data="admin_back")])
    return text, InlineKeyboardMarkup(keyboard)


def is_admin(update: Update) -> bool:
    username = (update.effective_user.username or "").casefold()
    owner = os.getenv("OWNER_USERNAME", "").lstrip("@").casefold()
    return bool(username and (username == owner or username in load_admins()))


def parse_line(line: str) -> tuple[str, str] | None:
    if "," not in line:
        return None
    nickname, username = (part.strip() for part in line.split(",", 1))
    if not nickname or not username:
        return None
    return nickname, username


def display(person: dict[str, str]) -> str:
    return f"{person['nickname']}, {person['username']}"


def matches_removed_player(person: object, usernames: set[str]) -> bool:
    if not isinstance(person, dict) or not isinstance(person.get("username"), str):
        return False
    username = stored_username(person)
    if username:
        return username in usernames
    legacy = legacy_username_match(person["username"])
    return bool(legacy and {username_key(legacy[1]), username_key(legacy[3])} & usernames)


def remove_players(usernames: set[str]) -> tuple[int, int]:
    participants = load_participants()
    remaining = [person for person in participants if stored_username(person) not in usernames]
    assignments = load_assignments()
    kept_assignments = [
        row for row in assignments
        if not isinstance(row, dict) or not any(
            matches_removed_player(row.get(role), usernames) for role in ("giver", "recipient")
        )
    ]
    pairs = load_pairs()
    kept_pairs = [
        pair for pair in pairs
        if not isinstance(pair, list) or not any(matches_removed_player(person, usernames) for person in pair)
    ]
    removed = len(participants) - len(remaining)
    if removed:
        save_participants(remaining)
    if kept_assignments != assignments:
        save_assignments(kept_assignments)
    if kept_pairs != pairs:
        save_pairs(kept_pairs)
    cleaned = len(assignments) - len(kept_assignments) + len(pairs) - len(kept_pairs)
    return removed, cleaned


def removal_message(removed: int, cleaned: int) -> str:
    if removed:
        return f"🗑 Удалено игроков: {removed}"
    if cleaned:
        return "🧹 Удалены старые записи о подарках этого игрока."
    return "⚠️ Игрок уже удалён или такого @username нет в списке."


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_chat.type == "private":
        await my_gift(update, context)
        return
    if not allowed_thread(update):
        return
    if is_admin(update):
        text = (
            "🎅🎄 Хо-хо-хо! Админ Санты у руля! 🎁\n\n"
            "➕ /add или /+ — добавить участника\n"
            "📜 /list — список игроков\n"
            "🎁 /pairs — составить пары\n"
            "🧹 /clear — очистить список\n"
            "🛠 /admin — меню администратора\n"
            "❓ /help — справка"
        )
    else:
        text = (
            "🎅🎄 Хо-хо-хо! Добро пожаловать в тайную мастерскую Санты! 🎁\n\n"
            "🎁 /mygift — узнать, кому ты даришь подарок\n"
            "❓ /help — помощь\n\n"
            "🤫 Остальные кнопки спрятаны в мешке Санты!"
        )
    await update.message.reply_text(text)


async def add_participants(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not allowed_thread(update):
        return
    participants = load_participants()
    existing = {p["username"].lstrip("@").casefold() for p in participants}
    added, errors, duplicates = [], [], []

    for raw_line in update.message.text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        parsed = parse_line(line)
        if parsed is None:
            errors.append(line)
            continue
        nickname, username = parsed
        key = username.lstrip("@").casefold()
        if key in existing:
            duplicates.append(line)
            continue
        participants.append({"nickname": nickname, "username": username})
        existing.add(key)
        added.append(f"{nickname}, {username}")

    save_participants(participants)
    response = [
        f"🎅 Санта записал участников: {len(added)}. Всего в списке: {len(participants)}."
    ]
    if errors:
        response.append("⚠️ Не распознаны (нужен формат `ник, юз`):\n" + "\n".join(errors))
    if duplicates:
        response.append("🎁 Санта уже знает этих участников, поэтому пропустил дубликаты: " + ", ".join(duplicates))
    await update.message.reply_text("\n\n".join(response))


async def add_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not allowed_thread(update):
        return
    if not is_admin(update):
        await update.message.reply_text("🎅 Хо-хо-хо! Санта заметил попытку залезть в админский мешок. Тебе доступны /help и /mygift 😉")
        return
    text = update.message.text.strip()
    participant_text = text[4:].strip() if text.startswith("/add") else text[2:].strip()
    if participant_text:
        assignment_lines = [line.strip().rstrip("\\") for line in participant_text.splitlines() if line.strip()]
        assignment_lines = [line for line in assignment_lines if re.search(r"@?[A-Za-z0-9_]{3,32}.*?\s+дарит\s+.*?@?[A-Za-z0-9_]{3,32}", line, re.IGNORECASE)]
        if len(assignment_lines) > 1:
            for line in assignment_lines:
                original_text = update.message.text
                update.message.text = "/+ " + line
                await add_command(update, context)
                update.message.text = original_text
            await update.message.reply_text(f"✅ Восстановлено назначений: {len(assignment_lines)} 🎁")
            return
        assignment = re.search(r"@?([A-Za-z0-9_]{3,32}).*?\s+дарит\s+.*?@?([A-Za-z0-9_]{3,32})", participant_text, re.IGNORECASE)
        if assignment:
            giver_username = assignment.group(1).lstrip("@")
            recipient_username = assignment.group(2).lstrip("@")
            participants = load_participants()
            known = {p["username"].lstrip("@").casefold() for p in participants}
            for username in (giver_username, recipient_username):
                if username.casefold() not in known:
                    participants.append({"nickname": username, "username": "@" + username})
                    known.add(username.casefold())
            save_participants(participants)
            pairs = [pair for pair in load_pairs() if not any(
                p["username"].lstrip("@").casefold() in {giver_username.casefold(), recipient_username.casefold()}
                for p in pair
            )]
            giver = next(p for p in participants if p["username"].lstrip("@").casefold() == giver_username.casefold())
            recipient = next(p for p in participants if p["username"].lstrip("@").casefold() == recipient_username.casefold())
            pairs.append([giver, recipient])
            save_pairs(pairs)
            assignments = [a for a in load_assignments() if a.get("giver", {}).get("username", "").lstrip("@").casefold() != giver_username.casefold()]
            assignments.append({"giver": giver, "recipient": recipient})
            save_assignments(assignments)
            await update.message.reply_text(f"✅ Назначение сохранено: @{giver_username} дарит @{recipient_username} 🎁")
            return
        if "," not in participant_text and " дарит " not in participant_text.casefold():
            usernames = re.findall(r"@?[A-Za-z0-9_]{3,32}", participant_text)
            participants = load_participants()
            known = {p["username"].lstrip("@").casefold() for p in participants}
            added = []
            for username in usernames:
                username = username.lstrip("@")
                if username.casefold() not in known:
                    participants.append({"nickname": username, "username": "@" + username})
                    known.add(username.casefold())
                    added.append("@" + username)
            save_participants(participants)
            await update.message.reply_text(f"✅ Добавлено игроков: {len(added)}\n" + ("\n".join(added) if added else "Все уже были в списке."))
            return
        update.message.text = participant_text
        await add_participants(update, context)
    else:
        context.user_data["waiting_participant"] = True
        await update.message.reply_text("🎁 Напиши участника следующей строкой в формате:\nник, юз")


async def remove_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not allowed_thread(update):
        return
    if not is_admin(update):
        await update.message.reply_text("🎅 Удалять игроков может только администратор.")
        return
    raw = update.message.text[2:].strip()
    usernames = {username_key(token) for token in raw.split()}
    if not usernames or "" in usernames:
        await update.message.reply_text("🗑 Формат: /- @username")
        return
    await update.message.reply_text(removal_message(*remove_players(usernames)))


async def list_participants(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not allowed_thread(update):
        return
    if not is_admin(update):
        await update.message.reply_text("🔒 Полный список доступен только администраторам. Напиши мне в личке /mygift.")
        return
    participants = load_participants()
    if not participants:
        await update.message.reply_text("🎄 Праздничный список пока пуст. Отправьте участников в формате `ник, юз`.", parse_mode="Markdown")
        return
    text = "📜 Праздничный список участников ({}):\n{}".format(
        len(participants), "\n".join(f"{i}. {display(p)}" for i, p in enumerate(participants, 1))
    )
    await update.message.reply_text(text)


async def make_pairs(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not allowed_thread(update):
        return
    if not is_admin(update):
        await update.message.reply_text("🔒 Составлять и просматривать все пары могут только администраторы.")
        return
    participants = load_participants()
    if len(participants) < 2:
        await update.message.reply_text("🎅 Для волшебной жеребьёвки нужно минимум два участника.")
        return
    try:
        assignments = create_assignments(participants)
    except ValueError as exc:
        await update.message.reply_text(f"⚠️ {exc}")
        return
    text = "🎄✨ Тайные подарки распределены! ✨🎄\n\n" + assignment_text(assignments)
    text += "\n\n🎅 Никто не дарит сам себе, а ручные назначения сохранены!"
    await update.message.reply_text(text)


async def clear(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not allowed_thread(update):
        return
    if not is_admin(update):
        await update.message.reply_text("🔒 Очищать список могут только администраторы.")
        return
    save_participants([])
    save_pairs([])
    save_assignments([])
    await update.message.reply_text("🧹🎄 Санта очистил праздничный список. Можно начинать новый розыгрыш!")


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not allowed_thread(update):
        return
    if is_admin(update):
        text = ("🎅 Справка администратора\n\n"
                "Добавить: /+ Ник, @username\nПары: /pairs\nСписок: /list\n"
                "Очистить: /clear\nАдмин-меню: /admin")
    else:
        text = ("🎅 Помощь\n\n"
                "🎁 /mygift — узнать, кому ты даришь подарок\n"
                "🤫 Другие команды доступны только Санте-админу.")
    await update.message.reply_text(text)


async def my_gift(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Показывает участнику его пару только в личном чате с ботом."""
    if update.effective_chat.type != "private":
        await update.message.reply_text("🎁 Напиши мне эту команду в личных сообщениях: /mygift")
        return
    username = username_key(update.effective_user.username or "")
    if not username:
        await update.message.reply_text("⚠️ У тебя нет username в Telegram. Установи его и повтори команду.")
        return
    participants = load_participants()
    if not any(stored_username(person) == username for person in participants):
        await update.message.reply_text("🎄 Тебя пока нет в списке участников. Попроси администратора добавить тебя.")
        return
    assignment = next(
        (row for row in active_assignments(participants) if stored_username(row["giver"]) == username),
        None,
    )
    if assignment is None:
        await update.message.reply_text("🎅 Ты участвуешь! Санта пока не назначил тебе получателя.")
        return
    await update.message.reply_text(
        f"🎅 Хо-хо-хо! Я Санта-Клаус!\n\n"
        f"{random.choice(GIFT_PHRASES).format(recipient=display(assignment['recipient']))}\n\n"
        "🤫 Никому не показывай этот секрет!"
    )


async def admin_menu(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not allowed_thread(update):
        return
    if not is_admin(update):
        await update.message.reply_text("⛔ Это меню доступно только администраторам Санты.")
        return
    keyboard = [
        [InlineKeyboardButton("👥 Список игроков", callback_data="admin_players")],
        [InlineKeyboardButton("👤 Показать список мне", callback_data="admin_private")],
        [InlineKeyboardButton("📢 Показать список в группе", callback_data="admin_group")],
        [InlineKeyboardButton("🎁 Полный список", callback_data="admin_overview")],
        [InlineKeyboardButton("🎲 Составить пары заново", callback_data="admin_shuffle")],
        [InlineKeyboardButton("✏️ Изменить пару", callback_data="admin_edit")],
        [InlineKeyboardButton("🗑 Удалить участника", callback_data="admin_remove")],
        [InlineKeyboardButton("📌 Привязать эту ветку", callback_data="admin_bind")],
        [InlineKeyboardButton("➕ Добавить администратора", callback_data="admin_add")],
        [InlineKeyboardButton("👑 Список администраторов", callback_data="admin_list")],
    ]
    await update.message.reply_text("🎅 Админ-меню Санты:", reply_markup=InlineKeyboardMarkup(keyboard))


async def admin_button(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if query.data != "admin_bind" and not allowed_thread(update):
        await query.answer()
        return
    if not is_admin(update):
        await query.answer("⛔ Доступ запрещён.", show_alert=True)
        return
    if not query.data.startswith("admin_remove_user:"):
        await query.answer()
    if query.data == "admin_add":
        context.user_data["waiting_admin_username"] = True
        await query.message.reply_text("Отправь username нового администратора, например: @username")
    elif query.data == "admin_bind":
        chat = update.effective_chat
        thread_id = getattr(query.message, "message_thread_id", None)
        if thread_id is None:
            await query.message.reply_text("⚠️ Нажми эту кнопку внутри форумной ветки Telegram.")
        else:
            save_config({"chat_id": chat.id, "thread_id": thread_id})
            await query.message.reply_text("✅ Бот привязан к этой ветке. В других ветках он отвечать не будет.")
    elif query.data == "admin_list":
        admins = load_admins()
        owner = os.getenv("OWNER_USERNAME", "не указан")
        text = "👑 Главный администратор: @" + owner + "\n\nДополнительные администраторы:\n"
        text += "\n".join("• @" + x for x in admins) if admins else "пока нет"
        await query.message.reply_text(text)
    elif query.data == "admin_players":
        text, keyboard = players_keyboard(0)
        await query.message.reply_text(text, reply_markup=keyboard)
    elif query.data.startswith("admin_players_page:"):
        _, page, mode = query.data.split(":")
        text, keyboard = players_keyboard(int(page), bool(int(mode)))
        await query.edit_message_text(text, reply_markup=keyboard)
    elif query.data == "admin_private":
        participants = load_participants()
        text = "👤 Список игроков лично для администратора:\n" + ("\n".join(f"{i}. {display(p)}" for i, p in enumerate(participants, 1)) if participants else "список пуст")
        await context.bot.send_message(chat_id=query.from_user.id, text=text)
        await query.message.reply_text("✅ Список отправлен тебе в личные сообщения.")
    elif query.data == "admin_group":
        participants = load_participants()
        text = "📢 Список игроков в группе:\n" + ("\n".join(f"{i}. {display(p)}" for i, p in enumerate(participants, 1)) if participants else "список пуст")
        await query.message.reply_text(text)
    elif query.data in {"admin_pairs", "admin_overview"}:
        await send_admin_overview(update, context)
    elif query.data == "admin_shuffle":
        participants = load_participants()
        if len(participants) < 2:
            await query.message.reply_text("Нужно минимум два игрока.")
        else:
            try:
                assignments = create_assignments(participants)
                await query.message.reply_text("🎲 Назначения обновлены:\n" + assignment_text(assignments))
            except ValueError as exc:
                await query.message.reply_text(f"⚠️ {exc}")
    elif query.data == "admin_edit":
        context.user_data["waiting_pair_edit"] = True
        await query.message.reply_text("✏️ Отправь двух игроков одной строкой:\nник1, юз1 ↔ ник2, юз2")
    elif query.data == "admin_remove":
        text, keyboard = players_keyboard(0, remove_mode=True)
        await query.message.reply_text(text, reply_markup=keyboard)
    elif query.data.startswith("admin_remove_user:"):
        username = username_key(query.data.split(":", 1)[1])
        if not username:
            await query.answer("Обнови меню командой /admin.", show_alert=True)
            return
        removed, cleaned = remove_players({username})
        await query.answer(removal_message(removed, cleaned))
        if removed:
            text, keyboard = players_keyboard(0, remove_mode=True)
            await query.edit_message_text(text, reply_markup=keyboard)
    elif query.data == "admin_back":
        keyboard = [[InlineKeyboardButton("👥 Список игроков", callback_data="admin_players")],
                    [InlineKeyboardButton("🗑 Удалить участника", callback_data="admin_remove")],
                    [InlineKeyboardButton("🎁 Полный список", callback_data="admin_overview")]]
        await query.edit_message_text("🎅 Админ-меню Санты:", reply_markup=InlineKeyboardMarkup(keyboard))


async def admin_overview_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not allowed_thread(update):
        return
    if not is_admin(update):
        await update.message.reply_text("⛔ Эта команда доступна только администратору.")
        return
    await send_admin_overview(update, context)


async def send_admin_overview(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    text = "🎁 Полный список подарков:\n\n" + assignment_overview(load_participants())
    if update.effective_chat.type == "private":
        await send_long_message(message.reply_text, text)
        return

    try:
        await send_long_message(
            lambda part: context.bot.send_message(chat_id=update.effective_user.id, text=part),
            text,
        )
    except (Forbidden, BadRequest):
        await message.reply_text("🔒 Открой личку с ботом, нажми /start и отправь /who.")
    else:
        await message.reply_text("🔒 Полный список отправлен тебе в личку.")


async def route_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if context.user_data.pop("waiting_remove_participant", False):
        if not allowed_thread(update) or not is_admin(update):
            return
        username = username_key(update.message.text)
        if not username:
            await update.message.reply_text("🗑 Формат: /- @username")
            return
        await update.message.reply_text(removal_message(*remove_players({username})))
        return
    if context.user_data.pop("waiting_pair_edit", False):
        parts = [x.strip() for x in update.message.text.replace("↔", "|").split("|")]
        if len(parts) != 2:
            await update.message.reply_text("⚠️ Формат: ник1, юз1 ↔ ник2, юз2")
            return
        first, second = parse_line(parts[0]), parse_line(parts[1])
        if not first or not second:
            await update.message.reply_text("⚠️ Формат: ник1, юз1 ↔ ник2, юз2")
            return
        p1 = {"nickname": first[0], "username": first[1]}
        p2 = {"nickname": second[0], "username": second[1]}
        pairs = [pair for pair in load_pairs() if not any(x["username"].casefold() in {p1["username"].casefold(), p2["username"].casefold()} for x in pair)]
        pairs.append([p1, p2])
        save_pairs(pairs)
        assignments = [a for a in load_assignments() if a.get("giver", {}).get("username", "").lstrip("@").casefold() != p1["username"].lstrip("@").casefold()]
        assignments.append({"giver": p1, "recipient": p2})
        save_assignments(assignments)
        await update.message.reply_text("✅ Пара изменена:\n" + pairs_text(pairs))
        return
    if context.user_data.pop("waiting_admin_username", False):
        username = update.message.text.strip().split()[0].lstrip("@").casefold()
        admins = load_admins()
        if username and username not in admins:
            admins.append(username)
            save_admins(admins)
        await update.message.reply_text(f"✅ Пользователь @{username} получил доступ к /admin.")
        return
    if context.user_data.pop("waiting_participant", False):
        await add_participants(update, context)
        return
    if not is_admin(update):
        await update.message.reply_text("🦌 Я услышал тебя, но список игроков охраняют эльфы. Используй /mygift 🎁")
        return
    await add_participants(update, context)


def main() -> None:
    load_env_file()
    token = os.getenv("BOT_TOKEN")
    if not token:
        raise RuntimeError("Не задан BOT_TOKEN")
    app = Application.builder().token(token).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("pairs", make_pairs))
    app.add_handler(CommandHandler("list", list_participants))
    app.add_handler(CommandHandler("clear", clear))
    app.add_handler(CommandHandler("help", help_command))
    app.add_handler(CommandHandler("mygift", my_gift))
    app.add_handler(CommandHandler("add", add_command))
    app.add_handler(CommandHandler("admin", admin_menu))
    app.add_handler(CommandHandler("who", admin_overview_command))
    app.add_handler(CallbackQueryHandler(admin_button, pattern="^admin_"))
    app.add_handler(MessageHandler(filters.Regex(r"^/\+"), add_command))
    app.add_handler(MessageHandler(filters.Regex(r"^/-"), remove_command))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, route_text))
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
