import asyncio
import logging
import os
import sqlite3
from html import escape as html_escape
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation

from aiogram import Bot, Dispatcher, F
from aiogram.enums import ParseMode
from aiogram.client.default import DefaultBotProperties
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton,
    ReplyKeyboardMarkup, KeyboardButton, ReplyKeyboardRemove
)
from aiogram.utils.keyboard import InlineKeyboardBuilder

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
ADMIN_ID = int(os.getenv("ADMIN_ID", "6780071717"))
CHANNEL_ID = os.getenv("CHANNEL_ID", "-1004396970348").strip()
CHANNEL_URL = os.getenv("CHANNEL_URL", "https://t.me/+VM1z0xqxTQEyNmFi").strip()
SUPPORT_USERNAME = os.getenv("SUPPORT_USERNAME", "s2nexvoid").strip().lstrip("@")
DB_PATH = os.getenv("DB_PATH", "s2nex.sqlite3")

if not BOT_TOKEN:
    raise RuntimeError("Set BOT_TOKEN in the hosting environment.")
if not CHANNEL_ID:
    logging.warning("CHANNEL_ID is not set: subscription checks will be unavailable.")

logging.basicConfig(level=logging.INFO)
bot = Bot(BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
dp = Dispatcher()


def db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS admins(user_id INTEGER PRIMARY KEY);
        CREATE TABLE IF NOT EXISTS users(user_id INTEGER PRIMARY KEY, first_name TEXT, username TEXT, created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS products(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            kind TEXT NOT NULL,
            category TEXT NOT NULL DEFAULT 'Без категории',
            title TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            price REAL NOT NULL DEFAULT 0,
            file_id TEXT NOT NULL,
            file_name TEXT,
            platform TEXT NOT NULL DEFAULT '',
            active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS orders(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            product_id INTEGER NOT NULL,
            amount REAL NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            receipt_file_id TEXT,
            duration_days INTEGER NOT NULL DEFAULT 30,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS payment_methods(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            details TEXT NOT NULL,
            active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS product_keys(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            product_id INTEGER NOT NULL,
            duration_days INTEGER NOT NULL DEFAULT 30,
            key_text TEXT NOT NULL,
            used_order_id INTEGER,
            created_at TEXT NOT NULL,
            UNIQUE(product_id, duration_days, key_text)
        );
        CREATE TABLE IF NOT EXISTS duration_prices(
            product_id INTEGER NOT NULL,
            duration_days INTEGER NOT NULL,
            price REAL NOT NULL,
            PRIMARY KEY(product_id, duration_days)
        );
        """)
        # Migrate databases created by earlier bot versions.
        product_cols = {row["name"] for row in c.execute("PRAGMA table_info(products)")}
        if "platform" not in product_cols:
            c.execute("ALTER TABLE products ADD COLUMN platform TEXT NOT NULL DEFAULT ''")
        c.execute(
            "UPDATE products SET platform=LOWER(category) WHERE kind='paid' AND platform='' AND LOWER(category) IN ('android','ios')"
        )
        order_cols = {row["name"] for row in c.execute("PRAGMA table_info(orders)")}
        if "duration_days" not in order_cols:
            c.execute("ALTER TABLE orders ADD COLUMN duration_days INTEGER NOT NULL DEFAULT 30")
        key_cols = {row["name"] for row in c.execute("PRAGMA table_info(product_keys)")}
        if "duration_days" not in key_cols:
            c.execute("ALTER TABLE product_keys ADD COLUMN duration_days INTEGER NOT NULL DEFAULT 30")
        c.execute("INSERT OR IGNORE INTO admins(user_id) VALUES(?)", (ADMIN_ID,))
        c.execute("INSERT OR IGNORE INTO admins(user_id) VALUES(?)", (8571178344,))


def is_admin(user_id: int) -> bool:
    with db() as c:
        return c.execute("SELECT 1 FROM admins WHERE user_id=?", (user_id,)).fetchone() is not None


def main_keyboard(user_id=None):
    rows = [
        [KeyboardButton(text="FREE ANDROID"), KeyboardButton(text="FREE IOS")],
        [KeyboardButton(text="BUY CHEAT")],
        [KeyboardButton(text="ПОДДЕРЖКА")]
    ]
    if user_id is not None and is_admin(user_id):
        rows.append([KeyboardButton(text="🛠 АДМИН-ПАНЕЛЬ")])
    return ReplyKeyboardMarkup(
        keyboard=rows,
        resize_keyboard=True
    )


def admin_keyboard():
    b = InlineKeyboardBuilder()
    b.button(text="➕ Добавить товар", callback_data="adm:add")
    b.button(text="📦 Список товаров", callback_data="adm:list")
    b.button(text="🗑 Удалить товар", callback_data="adm:delete")
    b.button(text="👮 Администраторы", callback_data="adm:admins")
    b.button(text="💳 Реквизиты оплаты", callback_data="adm:payments")
    b.button(text="🔑 Ключи читов", callback_data="adm:keys")
    b.button(text="📣 Рассылка", callback_data="adm:broadcast")
    b.button(text="🛠 Проверить канал", callback_data="adm:channel")
    b.adjust(1)
    return b.as_markup()


async def subscribed(user_id: int) -> bool:
    if not CHANNEL_ID:
        return False
    try:
        member = await bot.get_chat_member(CHANNEL_ID, user_id)
        return member.status in {"member", "administrator", "creator"}
    except Exception:
        logging.exception("Subscription check failed")
        return False


def remember_user(user):
    if not user:
        return
    with db() as c:
        c.execute(
            "INSERT INTO users(user_id,first_name,username,created_at) VALUES(?,?,?,?) "
            "ON CONFLICT(user_id) DO UPDATE SET first_name=excluded.first_name, username=excluded.username",
            (user.id, user.first_name or "", user.username or "", datetime.now(timezone.utc).isoformat())
        )


async def subscription_gate(target: Message | CallbackQuery) -> bool:
    user_id = target.from_user.id
    if await subscribed(user_id):
        return True
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📢 Подписаться на канал", url=CHANNEL_URL)],
        [InlineKeyboardButton(text="🔄 Проверить подписку", callback_data="check_sub")]
    ])
    text = "Чтобы получить доступ к товарам S2NEX, подпишись на наш канал и нажми «Проверить подписку»."
    if isinstance(target, Message):
        await target.answer(text, reply_markup=kb)
    else:
        await target.message.answer(text, reply_markup=kb)
        await target.answer()
    return False


class AddProduct(StatesGroup):
    kind = State()
    platform = State()
    category = State()
    title = State()
    description = State()
    price_days = State()
    price = State()
    file = State()


class AddAdmin(StatesGroup):
    user_id = State()


class Receipt(StatesGroup):
    upload = State()


class Broadcast(StatesGroup):
    message = State()


class PaymentMethod(StatesGroup):
    title = State()
    details = State()


class ProductKeys(StatesGroup):
    product = State()
    duration = State()
    keys = State()


@dp.message(CommandStart())
async def start(message: Message):
    remember_user(message.from_user)
    await message.answer(
        "<b>Добро пожаловать в S2NEX!</b>\n"
        "Здесь ты можешь скачать бесплатные или купить продукты для CF.",
        reply_markup=main_keyboard(message.from_user.id)
    )


@dp.message(F.text == "🛠 АДМИН-ПАНЕЛЬ")
async def admin_button(message: Message):
    if not is_admin(message.from_user.id):
        return await message.answer("⛔ Доступ запрещён.")
    await message.answer("<b>Панель администратора S2NEX</b>", reply_markup=admin_keyboard())


@dp.message(Command("admin"))
async def admin(message: Message):
    if not is_admin(message.from_user.id):
        return await message.answer("⛔ Доступ запрещён.")
    await message.answer("<b>Панель администратора S2NEX</b>", reply_markup=admin_keyboard())


@dp.message(F.text == "ПОДДЕРЖКА")
async def support(message: Message):
    remember_user(message.from_user)
    if not SUPPORT_USERNAME:
        return await message.answer("Поддержка пока не настроена.")
    await message.answer(f"Поддержка: @{SUPPORT_USERNAME}")


async def show_products(message: Message, kind: str):
    remember_user(message.from_user)
    if kind != "paid" and not await subscription_gate(message):
        return
    with db() as c:
        rows = c.execute(
            "SELECT id,title,description,price FROM products WHERE kind=? AND active=1 ORDER BY id DESC",
            (kind,)
        ).fetchall()
    if not rows:
        return await message.answer("Пока товаров нет. Загляни позже.")
    for p in rows:
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(
                text=("📥 Получить" if kind != "paid" else f"🛒 Купить — {p['price']:.2f}"),
                callback_data=f"product:{p['id']}"
            )]
        ])
        desc = (p["description"] or "").strip()
        await message.answer(
            f"<b>{p['title']}</b>\n{desc}" + (f"\nЦена: <b>{p['price']:.2f}</b>" if kind == "paid" else ""),
            reply_markup=kb
        )


@dp.message(F.text == "FREE ANDROID")
async def free_android(message: Message):
    await show_products(message, "android")


@dp.message(F.text == "FREE IOS")
async def free_ios(message: Message):
    await show_products(message, "ios")


@dp.message(F.text == "BUY CHEAT")
async def paid(message: Message):
    remember_user(message.from_user)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🤖 ANDROID", callback_data="paidplatform:user:android")],
        [InlineKeyboardButton(text="🍎 IOS", callback_data="paidplatform:user:ios")]
    ])
    await message.answer("Выбери платформу:", reply_markup=kb)


@dp.callback_query(F.data.startswith("paidplatform:user:"))
async def paid_platform_user(call: CallbackQuery):
    platform = call.data.rsplit(":", 1)[1]
    remember_user(call.from_user)
    with db() as c:
        rows = c.execute(
            "SELECT id,title,description FROM products WHERE kind='paid' AND platform=? AND active=1 ORDER BY id DESC",
            (platform,)
        ).fetchall()
    if not rows:
        await call.message.answer(f"Платных читов для {platform.upper()} пока нет.")
    for p in rows:
        kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="🛒 Выбрать период", callback_data=f"product:{p['id']}")
        ]])
        await call.message.answer(
            f"<b>{p['title']}</b>\n{(p['description'] or '').strip()}",
            reply_markup=kb
        )
    await call.answer()


@dp.callback_query(F.data == "check_sub")
async def check_sub(call: CallbackQuery):
    if await subscribed(call.from_user.id):
        await call.message.answer("✅ Подписка подтверждена. Выбери раздел в меню.", reply_markup=main_keyboard(call.from_user.id))
    else:
        await call.answer("Подписка не найдена. Подпишись и попробуй снова.", show_alert=True)


@dp.callback_query(F.data.startswith("product:"))
async def product_click(call: CallbackQuery, state: FSMContext):
    remember_user(call.from_user)
    product_id = int(call.data.split(":")[1])
    with db() as c:
        p = c.execute("SELECT * FROM products WHERE id=? AND active=1", (product_id,)).fetchone()
    if not p:
        return await call.answer("Товар не найден.", show_alert=True)
    if p["kind"] in ("android", "ios") and not await subscription_gate(call):
        return
    if p["kind"] in ("android", "ios"):
        await bot.send_document(call.from_user.id, p["file_id"], caption=f"🎁 {p['title']}")
        return await call.answer("Файл отправлен.")
    with db() as c:
        price_rows = c.execute(
            "SELECT duration_days,price FROM duration_prices WHERE product_id=? ORDER BY duration_days",
            (product_id,)
        ).fetchall()
        if not price_rows:
            price_rows = [dict(duration_days=d, price=p["price"]) for d in (1, 7, 14, 30, 60)]
    b = InlineKeyboardBuilder()
    has_stock = False
    for row in price_rows:
        days = row["duration_days"]
        available = c.execute(
            "SELECT COUNT(*) FROM product_keys WHERE product_id=? AND duration_days=? AND used_order_id IS NULL",
            (product_id, days)
        ).fetchone()[0]
        if available:
            has_stock = True
            b.button(text=f"{days} дн. — {row['price']:.2f}", callback_data=f"period:{product_id}:{days}")
    b.adjust(1)
    if not has_stock:
        return await call.answer("Для этого чита пока нет ключей. Сообщи администратору.", show_alert=True)
    await call.message.answer(f"<b>{p['title']}</b>\nВыбери срок действия ключа:", reply_markup=b.as_markup())
    await call.answer()


@dp.callback_query(F.data.startswith("period:"))
async def choose_period(call: CallbackQuery, state: FSMContext):
    _, product_id_s, days_s = call.data.split(":")
    product_id, days = int(product_id_s), int(days_s)
    if days not in (1, 7, 14, 30, 60):
        return await call.answer("Неверный период.", show_alert=True)
    with db() as c:
        p = c.execute("SELECT * FROM products WHERE id=? AND kind='paid' AND active=1", (product_id,)).fetchone()
        price_row = c.execute(
            "SELECT price FROM duration_prices WHERE product_id=? AND duration_days=?",
            (product_id, days)
        ).fetchone()
        if not price_row:
            price = p["price"] if p else 0
        else:
            price = price_row["price"]
        available = c.execute(
            "SELECT COUNT(*) FROM product_keys WHERE product_id=? AND duration_days=? AND used_order_id IS NULL",
            (product_id, days)
        ).fetchone()[0]
        methods = c.execute("SELECT title,details FROM payment_methods WHERE active=1 ORDER BY id").fetchall()
    if not p:
        return await call.answer("Товар не найден.", show_alert=True)
    if available < 1:
        return await call.answer(f"Ключей на {days} дней нет в наличии.", show_alert=True)
    with db() as c:
        cur = c.execute(
            "INSERT INTO orders(user_id,product_id,amount,status,duration_days,created_at) VALUES(?,?,?,'awaiting_receipt',?,?)",
            (call.from_user.id, product_id, price, days, datetime.now(timezone.utc).isoformat())
        )
        order_id = cur.lastrowid
    payment_text = "\n\n".join(
        f"<b>{m['title']}</b>\n{m['details']}" for m in methods
    ) or "Реквизиты пока не добавлены. Напиши в поддержку."
    await call.message.answer(
        f"Заказ №{order_id}\nТовар: <b>{p['title']}</b>\nПериод: <b>{days} дней</b>\n"
        f"К оплате: <b>{price:.2f}</b>\n\n<b>Реквизиты для оплаты:</b>\n{payment_text}\n\n"
        "После оплаты отправь сюда скриншот или PDF-чек. После ручной проверки бот выдаст файл и ключ."
    )
    await state.set_state(Receipt.upload)
    await state.update_data(order_id=order_id)
    await call.answer()


@dp.message(Receipt.upload, F.photo | F.document)
async def receive_receipt(message: Message, state: FSMContext):
    data = await state.get_data()
    order_id = data.get("order_id")
    file_id = message.photo[-1].file_id if message.photo else message.document.file_id
    with db() as c:
        c.execute("UPDATE orders SET receipt_file_id=?,status='review' WHERE id=? AND user_id=?",
                  (file_id, order_id, message.from_user.id))
    await message.answer("Чек отправлен администратору. Ожидай подтверждения.")
    with db() as c:
        order = c.execute(
            "SELECT o.id,o.amount,o.duration_days,p.title,p.platform FROM orders o JOIN products p ON p.id=o.product_id WHERE o.id=? AND o.user_id=?",
            (order_id, message.from_user.id)
        ).fetchone()
    if order:
        kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="✅ Подтвердить", callback_data=f"order:approve:{order_id}"),
            InlineKeyboardButton(text="❌ Отклонить", callback_data=f"order:reject:{order_id}")
        ]])
        caption = (
            f"🧾 Чек по заказу #{order_id}\n"
            f"Пользователь: {message.from_user.id}\n"
            f"Платформа: {(order['platform'] or '—').upper()}\n"
            f"Товар: {order['title']}\n"
            f"Срок: {order['duration_days']} дней\n"
            f"Сумма: {order['amount']:.2f}"
        )
        try:
            if message.photo:
                await bot.send_photo(ADMIN_ID, file_id, caption=caption, reply_markup=kb)
            else:
                await bot.send_document(ADMIN_ID, file_id, caption=caption, reply_markup=kb)
        except Exception:
            # Keep the receipt in the order even if Telegram cannot deliver the admin notification.
            await message.answer(
                "Чек сохранён, но уведомление администратору не доставлено. "
                "Проверь, что ADMIN_ID указан верно и бот может написать тебе."
            )
            raise
    await state.clear()


@dp.callback_query(F.data.startswith("order:"))
async def order_action(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        return await call.answer("Нет доступа.", show_alert=True)
    _, action, order_id_s = call.data.split(":")
    order_id = int(order_id_s)
    with db() as c:
        order = c.execute(
            "SELECT o.*,p.file_id,p.title,p.id AS pid FROM orders o JOIN products p ON p.id=o.product_id WHERE o.id=?",
            (order_id,)
        ).fetchone()
        if not order or order["status"] != "review":
            return await call.answer("Заказ уже обработан или не найден.", show_alert=True)
        if action == "approve":
            key_row = c.execute(
                "SELECT id,key_text FROM product_keys WHERE product_id=? AND duration_days=? AND used_order_id IS NULL ORDER BY id LIMIT 1",
                (order["pid"], order["duration_days"])
            ).fetchone()
            if not key_row:
                return await call.answer("Ключи закончились. Добавь ключи в админке, затем повтори.", show_alert=True)
            c.execute("UPDATE product_keys SET used_order_id=? WHERE id=? AND used_order_id IS NULL",
                      (order_id, key_row["id"]))
            c.execute("UPDATE orders SET status='paid' WHERE id=?", (order_id,))
        else:
            c.execute("UPDATE orders SET status='rejected' WHERE id=?", (order_id,))
    if action == "approve":
        await bot.send_document(order["user_id"], order["file_id"], caption=f"✅ Оплата подтверждена. {order['title']}")
        await bot.send_message(order["user_id"], f"🔑 <b>Твой ключ активации ({order['duration_days']} дней):</b>\n<code>{html_escape(key_row['key_text'])}</code>")
        await call.message.edit_caption((call.message.caption or "") + "\n\n✅ Подтверждено · файл и ключ выданы")
    else:
        await bot.send_message(order["user_id"], f"Оплата по заказу #{order_id} не подтверждена. Обратись в поддержку.")
        await call.message.edit_caption((call.message.caption or "") + "\n\n❌ Отклонено")
    await call.answer("Готово.")


@dp.callback_query(F.data == "adm:add")
async def add_start(call: CallbackQuery, state: FSMContext):
    if not is_admin(call.from_user.id):
        return await call.answer("Нет доступа.", show_alert=True)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="FREE ANDROID", callback_data="kind:android")],
        [InlineKeyboardButton(text="FREE IOS", callback_data="kind:ios")],
        [InlineKeyboardButton(text="Платный товар", callback_data="kind:paid")]
    ])
    await call.message.answer("Выбери тип товара:", reply_markup=kb)
    await state.set_state(AddProduct.kind)
    await call.answer()


@dp.callback_query(AddProduct.kind, F.data.startswith("kind:"))
async def add_kind(call: CallbackQuery, state: FSMContext):
    kind = call.data.split(":")[1]
    await state.update_data(kind=kind)
    if kind == "paid":
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🤖 ANDROID", callback_data="paidplatform:admin:android")],
            [InlineKeyboardButton(text="🍎 IOS", callback_data="paidplatform:admin:ios")]
        ])
        await call.message.answer("Для какой платформы добавляем платный чит?", reply_markup=kb)
        await state.set_state(AddProduct.platform)
    else:
        await call.message.answer("Укажи категорию товара (например: Android / iOS / Premium):")
        await state.set_state(AddProduct.category)
    await call.answer()


@dp.callback_query(AddProduct.platform, F.data.startswith("paidplatform:admin:"))
async def add_paid_platform(call: CallbackQuery, state: FSMContext):
    platform = call.data.rsplit(":", 1)[1]
    if platform not in ("android", "ios"):
        return await call.answer("Неверная платформа.", show_alert=True)
    await state.update_data(platform=platform, category=platform.upper(), duration_prices={})
    await call.message.answer("Название платного чита:")
    await state.set_state(AddProduct.title)
    await call.answer()


@dp.message(AddProduct.category)
async def add_category(message: Message, state: FSMContext):
    await state.update_data(category=message.text.strip()[:80])
    await message.answer("Название товара:")
    await state.set_state(AddProduct.title)


@dp.message(AddProduct.title)
async def add_title(message: Message, state: FSMContext):
    await state.update_data(title=message.text.strip()[:120])
    await message.answer("Описание товара (или отправь - если без описания):")
    await state.set_state(AddProduct.description)


@dp.message(AddProduct.description)
async def add_description(message: Message, state: FSMContext):
    await state.update_data(description="" if message.text.strip() == "-" else message.text.strip()[:1000])
    data = await state.get_data()
    if data["kind"] == "paid":
        await state.update_data(price_days_index=0)
        await message.answer("Укажи цену для ключа на 1 день:")
        await state.set_state(AddProduct.price)
    else:
        await state.update_data(price=0)
        await message.answer("Теперь отправь файл товара как документ (APK, ZIP и т.д.):")
        await state.set_state(AddProduct.file)


@dp.message(AddProduct.price)
async def add_price(message: Message, state: FSMContext):
    try:
        price = Decimal(message.text.replace(",", "."))
        if price <= 0 or price > Decimal("1000000"):
            raise InvalidOperation
    except (InvalidOperation, AttributeError):
        return await message.answer("Некорректная цена. Введи положительное число.")
    data = await state.get_data()
    periods = (1, 7, 14, 30, 60)
    index = data.get("price_days_index", 0)
    prices = data.get("duration_prices", {})
    prices[str(periods[index])] = float(price)
    index += 1
    if index < len(periods):
        await state.update_data(duration_prices=prices, price_days_index=index)
        await message.answer(f"Цена для ключа на {periods[index]} дней:")
        return
    await state.update_data(duration_prices=prices, price=float(prices["30"]))
    await message.answer("Теперь отправь файл чита как документ (APK, ZIP и т.д.):")
    await state.set_state(AddProduct.file)


@dp.message(AddProduct.file, F.document)
async def add_file(message: Message, state: FSMContext):
    data = await state.get_data()
    doc = message.document
    with db() as c:
        cur = c.execute(
            "INSERT INTO products(kind,category,title,description,price,file_id,file_name,platform,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
            (data["kind"], data["category"], data["title"], data["description"], data["price"],
             doc.file_id, doc.file_name, data.get("platform", ""), datetime.now(timezone.utc).isoformat())
        )
        product_id = cur.lastrowid
        if data["kind"] == "paid":
            for days, price in data["duration_prices"].items():
                c.execute(
                    "INSERT INTO duration_prices(product_id,duration_days,price) VALUES(?,?,?)",
                    (product_id, int(days), price)
                )
    await state.clear()
    await message.answer(f"✅ Товар «{data['title']}» добавлен.", reply_markup=main_keyboard(message.from_user.id))


@dp.message(AddProduct.file)
async def wrong_file(message: Message):
    await message.answer("Нужно отправить файл именно как документ, не как фото.")


@dp.callback_query(F.data == "adm:list")
async def list_products(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        return await call.answer("Нет доступа.", show_alert=True)
    with db() as c:
        rows = c.execute("SELECT id,kind,title,price,active FROM products ORDER BY id DESC").fetchall()
    if not rows:
        await call.message.answer("Товаров пока нет.")
    else:
        lines = [f"#{r['id']} [{r['kind']}] {r['title']} — {r['price']:.2f} — {'активен' if r['active'] else 'скрыт'}" for r in rows]
        await call.message.answer("\n".join(lines))
    await call.answer()


@dp.callback_query(F.data == "adm:delete")
async def delete_menu(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        return await call.answer("Нет доступа.", show_alert=True)
    with db() as c:
        rows = c.execute("SELECT id,title FROM products WHERE active=1 ORDER BY id DESC").fetchall()
    b = InlineKeyboardBuilder()
    for r in rows:
        b.button(text=f"Удалить: {r['title'][:35]}", callback_data=f"del:{r['id']}")
    b.adjust(1)
    await call.message.answer("Выбери товар:", reply_markup=b.as_markup() if rows else None)
    if not rows:
        await call.message.answer("Активных товаров нет.")
    await call.answer()


@dp.callback_query(F.data.startswith("del:"))
async def delete_product(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        return await call.answer("Нет доступа.", show_alert=True)
    product_id = int(call.data.split(":")[1])
    with db() as c:
        c.execute("UPDATE products SET active=0 WHERE id=?", (product_id,))
    await call.answer("Товар удалён из каталога.")
    await call.message.answer("✅ Товар удалён (заказы и история сохранены).")


@dp.callback_query(F.data == "adm:admins")
async def admins_menu(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        return await call.answer("Нет доступа.", show_alert=True)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="➕ Выдать права", callback_data="adm:grant")],
        [InlineKeyboardButton(text="📋 Список администраторов", callback_data="adm:show")]
    ])
    await call.message.answer("Управление администраторами:", reply_markup=kb)
    await call.answer()


@dp.callback_query(F.data == "adm:grant")
async def grant_start(call: CallbackQuery, state: FSMContext):
    if not is_admin(call.from_user.id):
        return await call.answer("Нет доступа.", show_alert=True)
    await call.message.answer("Отправь Telegram ID пользователя:")
    await state.set_state(AddAdmin.user_id)
    await call.answer()


@dp.message(AddAdmin.user_id)
async def grant_admin(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return await message.answer("Нет доступа.")
    try:
        uid = int(message.text.strip())
    except ValueError:
        return await message.answer("Нужен числовой Telegram ID.")
    with db() as c:
        c.execute("INSERT OR IGNORE INTO admins(user_id) VALUES(?)", (uid,))
    await state.clear()
    await message.answer(f"✅ Пользователь {uid} теперь администратор.")


@dp.callback_query(F.data == "adm:show")
async def show_admins(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        return await call.answer("Нет доступа.", show_alert=True)
    with db() as c:
        rows = c.execute("SELECT user_id FROM admins ORDER BY user_id").fetchall()
    await call.message.answer("Администраторы:\n" + "\n".join(str(r["user_id"]) for r in rows))
    await call.answer()


@dp.callback_query(F.data == "adm:broadcast")
async def broadcast_start(call: CallbackQuery, state: FSMContext):
    if not is_admin(call.from_user.id):
        return await call.answer("Нет доступа.", show_alert=True)
    await state.set_state(Broadcast.message)
    await call.message.answer("Отправь текст рассылки одним сообщением. Для отмены введи /cancel.")
    await call.answer()


@dp.message(Command("cancel"), Broadcast.message)
async def broadcast_cancel(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("Рассылка отменена.")


@dp.message(Broadcast.message)
async def broadcast_send(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        await state.clear()
        return await message.answer("Нет доступа.")
    if not message.text:
        return await message.answer("Поддерживается текстовая рассылка. Отправь обычный текст.")
    with db() as c:
        ids = [r["user_id"] for r in c.execute("SELECT user_id FROM users").fetchall()]
    sent = failed = 0
    for uid in ids:
        try:
            await bot.send_message(uid, message.text)
            sent += 1
        except Exception:
            failed += 1
    await state.clear()
    await message.answer(f"Рассылка завершена. Отправлено: {sent}. Не доставлено: {failed}. Всего в базе: {len(ids)}.")


@dp.callback_query(F.data == "adm:channel")
async def channel_diagnostic(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        return await call.answer("Нет доступа.", show_alert=True)
    if not CHANNEL_ID:
        await call.message.answer("CHANNEL_ID не задан в переменных окружения. Укажи числовой ID канала вида -100…")
        return await call.answer()
    try:
        chat = await bot.get_chat(CHANNEL_ID)
        me = await bot.get_me()
        bot_member = await bot.get_chat_member(chat.id, me.id)
        await call.message.answer(
            f"Канал найден: <b>{chat.title or chat.username or chat.id}</b>\n"
            f"Фактический ID: <code>{chat.id}</code>\n"
            f"Статус бота: <b>{bot_member.status}</b>\n\n"
            "Укажи этот ID в CHANNEL_ID на хостинге и перезапусти бота. Бот должен быть администратором канала."
        )
    except Exception as e:
        logging.exception("Channel diagnostic failed")
        await call.message.answer(
            f"Не удалось открыть канал по CHANNEL_ID=<code>{CHANNEL_ID}</code>.\n"
            "Проверь настоящий ID канала (обычно начинается с -100), права бота и настройки хостинга. "
            "После изменения перезапусти бота.\n"
            f"Ошибка Telegram: <code>{str(e)[:400]}</code>"
        )
    await call.answer()


@dp.callback_query(F.data == "adm:payments")
async def payment_settings(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        return await call.answer("Нет доступа.", show_alert=True)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="➕ Добавить реквизиты", callback_data="pay:add")],
        [InlineKeyboardButton(text="📋 Список реквизитов", callback_data="pay:list")]
    ])
    await call.message.answer("Реквизиты показываются покупателю при оформлении заказа. Проверка оплаты остаётся ручной.", reply_markup=kb)
    await call.answer()


@dp.callback_query(F.data == "pay:add")
async def payment_add_start(call: CallbackQuery, state: FSMContext):
    if not is_admin(call.from_user.id):
        return await call.answer("Нет доступа.", show_alert=True)
    await state.set_state(PaymentMethod.title)
    await call.message.answer("Напиши название способа оплаты (например, СБП, карта, криптовалюта):")
    await call.answer()


@dp.message(PaymentMethod.title)
async def payment_add_title(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        await state.clear()
        return await message.answer("Нет доступа.")
    title = (message.text or "").strip()[:80]
    if not title:
        return await message.answer("Название не должно быть пустым.")
    await state.update_data(payment_title=title)
    await state.set_state(PaymentMethod.details)
    await message.answer("Отправь реквизиты и инструкцию для покупателя одним сообщением.")


@dp.message(PaymentMethod.details)
async def payment_add_details(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        await state.clear()
        return await message.answer("Нет доступа.")
    details = (message.text or "").strip()[:1500]
    if not details:
        return await message.answer("Реквизиты не должны быть пустыми.")
    data = await state.get_data()
    with db() as c:
        c.execute("INSERT INTO payment_methods(title,details,created_at) VALUES(?,?,?)",
                  (data["payment_title"], details, datetime.now(timezone.utc).isoformat()))
    await state.clear()
    await message.answer("✅ Реквизиты добавлены. Они будут показаны в новых заказах.")


@dp.callback_query(F.data == "pay:list")
async def payment_list(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        return await call.answer("Нет доступа.", show_alert=True)
    with db() as c:
        rows = c.execute("SELECT id,title,details FROM payment_methods WHERE active=1 ORDER BY id").fetchall()
    if not rows:
        await call.message.answer("Реквизиты пока не добавлены.")
    for row in rows:
        kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="🗑 Удалить", callback_data=f"pay:del:{row['id']}")
        ]])
        await call.message.answer(f"<b>{row['title']}</b>\n{row['details']}", reply_markup=kb)
    await call.answer()


@dp.callback_query(F.data.startswith("pay:del:"))
async def payment_delete(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        return await call.answer("Нет доступа.", show_alert=True)
    method_id = int(call.data.rsplit(":", 1)[1])
    with db() as c:
        c.execute("UPDATE payment_methods SET active=0 WHERE id=?", (method_id,))
    await call.answer("Реквизиты удалены.")
    await call.message.edit_reply_markup(reply_markup=None)


@dp.callback_query(F.data == "adm:keys")
async def keys_menu(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        return await call.answer("Нет доступа.", show_alert=True)
    with db() as c:
        rows = c.execute("SELECT id,title FROM products WHERE kind='paid' AND active=1 ORDER BY id DESC").fetchall()
    b = InlineKeyboardBuilder()
    for row in rows:
        b.button(text=f"🔑 {row['title'][:35]}", callback_data=f"keys:product:{row['id']}")
    b.adjust(1)
    await call.message.answer("Выбери платный товар, для которого нужно пополнить запас ключей:", reply_markup=b.as_markup() if rows else None)
    if not rows:
        await call.message.answer("Сначала добавь платный товар.")
    await call.answer()


@dp.callback_query(F.data.startswith("keys:product:"))
async def keys_product(call: CallbackQuery, state: FSMContext):
    if not is_admin(call.from_user.id):
        return await call.answer("Нет доступа.", show_alert=True)
    product_id = int(call.data.rsplit(":", 1)[1])
    with db() as c:
        p = c.execute("SELECT title FROM products WHERE id=? AND kind='paid' AND active=1", (product_id,)).fetchone()
    if not p:
        return await call.answer("Товар не найден.", show_alert=True)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"{days} дней", callback_data=f"keys:duration:{days}")]
        for days in (1, 7, 14, 30, 60)
    ])
    await state.update_data(keys_product_id=product_id)
    await state.set_state(ProductKeys.duration)
    await call.message.answer(f"Товар: <b>{p['title']}</b>\nВыбери срок ключей, которые добавляешь:", reply_markup=kb)
    await call.answer()


@dp.callback_query(ProductKeys.duration, F.data.startswith("keys:duration:"))
async def keys_duration(call: CallbackQuery, state: FSMContext):
    if not is_admin(call.from_user.id):
        return await call.answer("Нет доступа.", show_alert=True)
    days = int(call.data.rsplit(":", 1)[1])
    if days not in (1, 7, 14, 30, 60):
        return await call.answer("Неверный срок.", show_alert=True)
    await state.update_data(keys_duration_days=days)
    await state.set_state(ProductKeys.keys)
    await call.message.answer(
        f"Отправь ключи на <b>{days} дней</b> одним сообщением — каждый ключ с новой строки. "
        "Дубликаты будут пропущены."
    )
    await call.answer()


@dp.message(ProductKeys.keys)
async def keys_add(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        await state.clear()
        return await message.answer("Нет доступа.")
    data = await state.get_data()
    values = list(dict.fromkeys(x.strip() for x in (message.text or "").splitlines() if x.strip()))
    if not values:
        return await message.answer("Не вижу ключей. Пришли по одному на строку.")
    added = 0
    with db() as c:
        for value in values:
            try:
                c.execute("INSERT INTO product_keys(product_id,duration_days,key_text,created_at) VALUES(?,?,?,?)",
                          (data["keys_product_id"], data["keys_duration_days"], value[:500], datetime.now(timezone.utc).isoformat()))
                added += 1
            except sqlite3.IntegrityError:
                pass
        remaining = c.execute(
            "SELECT COUNT(*) FROM product_keys WHERE product_id=? AND duration_days=? AND used_order_id IS NULL",
            (data["keys_product_id"], data["keys_duration_days"])
        ).fetchone()[0]
    await state.clear()
    await message.answer(f"✅ Добавлено ключей на {data['keys_duration_days']} дней: {added}. Свободно на этот срок: {remaining}.")


async def main():
    init_db()
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
