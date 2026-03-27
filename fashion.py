import asyncio
import os
import logging
from contextlib import closing

import psycopg2
from psycopg2.extras import DictCursor
from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import InlineQueryResultPhoto, InputFile
from aiogram.utils.keyboard import ReplyKeyboardBuilder, InlineKeyboardBuilder

# --- LOGGING SOZLAMALARI ---
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s"
)
logger = logging.getLogger(__name__)

# --- KONFIGURATSIYA ---
TOKEN = os.getenv("BOT_TOKEN")
ADMIN_ID = int(os.getenv("ADMIN_ID", "6317953379"))
DB_URL = os.getenv("DATABASE_URL")

class AdminStates(StatesGroup):
    waiting_for_category = State()
    waiting_for_photo = State()

class FatimaBot:
    def __init__(self):
        self.bot = Bot(token=TOKEN)
        self.dp = Dispatcher(storage=MemoryStorage())
        self._setup_handlers()

    def _get_db(self):
        """Baza bilan xavfsiz ulanish o'rnatish"""
        return psycopg2.connect(DB_URL, sslmode='require')

    def init_db(self):
        """Jadvallarni avtomat yaratish (Faqat bir marta)"""
        with closing(self._get_db()) as conn:
            with conn.cursor() as cur:
                cur.execute("""
                    CREATE TABLE IF NOT EXISTS fashion_items (
                        id SERIAL PRIMARY KEY,
                        category VARCHAR(100) NOT NULL,
                        file_id TEXT NOT NULL,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    );
                """)
                conn.commit()
        logger.info("✅ Ma'lumotlar bazasi strukturasi tekshirildi.")

    # --- HANDLERLAR ---
    def _setup_handlers(self):
        self.dp.message.register(self.cmd_start, Command("start"))
        self.dp.message.register(self.admin_panel, F.text == "➕ Yangi fason qo'shish", F.from_user.id == ADMIN_ID)
        self.dp.message.register(self.set_category, AdminStates.waiting_for_category)
        self.dp.message.register(self.set_photo, AdminStates.waiting_for_photo, F.photo)
        self.dp.inline_query.register(self.inline_gallery)
        self.dp.callback_query.register(self.process_order, F.data.startswith("order_"))

    async def cmd_start(self, message: types.Message):
        builder = ReplyKeyboardBuilder()
        try:
            with closing(self._get_db()) as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT DISTINCT category FROM fashion_items")
                    for (cat,) in cur.fetchall():
                        builder.button(text=cat, switch_inline_query_current_chat=cat)
        except Exception as e:
            logger.error(f"Kategoriyalarni yuklashda xato: {e}")

        if message.from_user.id == ADMIN_ID:
            builder.button(text="➕ Yangi fason qo'shish")

        builder.adjust(2)
        await message.answer(
            "🧵 **Fatima Atelye | Professional Service**\n\n"
            "Modalar galereyasini ko'rish uchun quyidagi bo'limlardan birini tanlang:",
            reply_markup=builder.as_markup(resize_keyboard=True),
            parse_mode="Markdown"
        )

    # --- ADMIN FUNKSIYALARI ---
    async def admin_panel(self, message: types.Message, state: FSMContext):
        await state.set_state(AdminStates.waiting_for_category)
        await message.answer("📂 Yangi bo'lim nomini kiriting (masalan: *Kechki ko'ylaklar*):", parse_mode="Markdown")

    async def set_category(self, message: types.Message, state: FSMContext):
        await state.update_data(category=message.text)
        await state.set_state(AdminStates.waiting_for_photo)
        await message.answer(f"📸 **{message.text}** uchun rasmni yuboring:")

    async def set_photo(self, message: types.Message, state: FSMContext):
        data = await state.get_data()
        file_id = message.photo[-1].file_id
        
        try:
            with closing(self._get_db()) as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "INSERT INTO fashion_items (category, file_id) VALUES (%s, %s)",
                        (data['category'], file_id)
                    )
                    conn.commit()
            await state.clear()
            await message.answer("✅ Muvaffaqiyatli saqlandi!", reply_markup=get_main_menu_static(ADMIN_ID))
        except Exception as e:
            logger.error(f"Saqlashda xato: {e}")
            await message.answer("❌ Xatolik yuz berdi.")

    # --- INLINE GALEREYA (PRO) ---
    async def inline_gallery(self, query: types.InlineQuery):
        category = query.query.strip()
        if not category: return

        results = []
        try:
            with closing(self._get_db()) as conn:
                with conn.cursor(cursor_factory=DictCursor) as cur:
                    cur.execute(
                        "SELECT * FROM fashion_items WHERE category ILIKE %s LIMIT 50",
                        (f"%{category}%",)
                    )
                    items = cur.fetchall()

            for item in items:
                # Telegram bot API orqali file_id dan rasm url hosil qilish
                img_url = f"https://api.telegram.org/bot{TOKEN}/getFile?file_id={item['file_id']}"
                
                results.append(InlineQueryResultPhoto(
                    id=str(item['id']),
                    photo_url=img_url,
                    thumbnail_url=img_url,
                    photo_file_id=item['file_id'],
                    caption=f"👗 Fason: {item['category']}\n✨ Fatima Atelye maxsus to'plami",
                    reply_markup=InlineKeyboardBuilder().button(
                        text="🛍 Buyurtma berish", callback_data=f"order_{item['id']}"
                    ).as_markup()
                ))
            await query.answer(results=results, cache_time=5, is_personal=True)
        except Exception as e:
            logger.error(f"Inline xatosi: {e}")

    async def process_order(self, callback: types.CallbackQuery):
        item_id = callback.data.split("_")[1]
        try:
            with closing(self._get_db()) as conn:
                with conn.cursor(cursor_factory=DictCursor) as cur:
                    cur.execute("SELECT * FROM fashion_items WHERE id = %s", (item_id,))
                    item = cur.fetchone()

            if item:
                client = callback.from_user
                info = f"🆕 **Yangi Buyurtma!**\n\n👤 Mijoz: {client.full_name}\n🆔 ID: `{client.id}`\n🔗 Link: @{client.username}\n📂 Bo'lim: {item['category']}"
                
                await self.bot.send_photo(ADMIN_ID, item['file_id'], caption=info, parse_mode="Markdown")
                await callback.answer("✅ Buyurtmangiz qabul qilindi, tez orada bog'lanamiz!", show_alert=True)
        except Exception as e:
            logger.error(f"Buyurtma xatosi: {e}")

    async def run(self):
        self.init_db()
        logger.info("🚀 Bot ishga tushdi...")
        await self.dp.start_polling(self.bot)

# --- YORDAMCHI FUNKSIYA ---
def get_main_menu_static(user_id):
    # Bu funksiya admin panel tugmasini qaytarish uchun kerak
    builder = ReplyKeyboardBuilder()
    # Kategoriyalarni startda ko'rsatadi
    if user_id == ADMIN_ID:
        builder.button(text="➕ Yangi fason qo'shish")
    return builder.as_markup(resize_keyboard=True)

if __name__ == "__main__":
    bot_app = FatimaBot()
    asyncio.run(bot_app.run())