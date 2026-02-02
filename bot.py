import os
import logging
import asyncio
from telegram import Update
from telegram.ext import Application, CommandHandler, MessageHandler, filters, ContextTypes
from rosreestr2coord import Area
from io import BytesIO

# === НАСТРОЙКА ЛОГГИРОВАНИЯ ===
logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.INFO,
    handlers=[
        logging.StreamHandler()  # Важно для Railway!
    ]
)
logger = logging.getLogger(__name__)

# === КОНФИГУРАЦИЯ ===
TOKEN = os.getenv('TELEGRAM_TOKEN')  # Берем из переменных окружения Railway
if not TOKEN:
    logger.error("❌ Токен не найден! Установите TELEGRAM_TOKEN в настройках Railway")
    raise ValueError("Токен бота не установлен")

# === КОМАНДЫ БОТА ===
async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Обработчик команды /start"""
    user = update.effective_user
    welcome_text = (
        f"👋 Привет, {user.first_name}!\n\n"
        "Я бот для получения границ кадастровых участков.\n\n"
        "📋 **Как использовать:**\n"
        "Просто отправь мне кадастровый номер.\n"
        "Например: `77:01:0001015:1234`\n\n"
        "⚠️ **Важно:** Данные из публичной кадастровой карты, "
        "не являются официальной выпиской из ЕГРН.\n\n"
        "🔄 Бот обрабатывает запросы до 30 секунд."
    )
    await update.message.reply_text(welcome_text, parse_mode='Markdown')

async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Обработчик команды /help"""
    help_text = (
        "📖 **Доступные команды:**\n"
        "/start - начать работу с ботом\n"
        "/help - показать эту справку\n\n"
        "📝 **Примеры кадастровых номеров:**\n"
        "• 77:01:0001015:1234 (Москва)\n"
        "• 50:01:0041004:567 (Московская область)\n"
        "• 38:06:144003:4723 (Иркутская область)\n\n"
        "⏳ **Обработка запроса занимает 5-20 секунд.**"
    )
    await update.message.reply_text(help_text, parse_mode='Markdown')

async def handle_cadastral_number(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Обработка кадастрового номера от пользователя"""
    cad_number = update.message.text.strip()
    user = update.effective_user
    
    logger.info(f"📥 Запрос от @{user.username} (ID: {user.id}): {cad_number}")
    
    # Простая валидация
    if cad_number.count(':') != 3:
        await update.message.reply_text(
            "❌ Неверный формат. Используйте: `XX:XX:XXXXXXX:XXXX`\n"
            "Пример: 50:01:0041004:567",
            parse_mode='Markdown'
        )
        return
    
    # Сообщение о начале обработки
    status_msg = await update.message.reply_text(
        f"🔍 Ищу участок `{cad_number}`...\n"
        "Это займет 5-20 секунд.",
        parse_mode='Markdown'
    )
    
    try:
        # === ИСПОЛЬЗУЕМ ROSREESTR2COORD ===
        area = Area(
            code=cad_number,
            area_type=1,        # 1 = Земельные участки
            with_log=False,     # Отключаем внутренние логи rosreestr2coord
            use_cache=True,     # Включаем кэширование (ускоряет повторные запросы)
            coord_out='EPSG:4326'  # Координаты в WGS84 (стандарт для карт)
        )
        
        # Обновляем статус
        await status_msg.edit_text(f"✅ Участок найден! Формирую GeoJSON...")
        
        # Получаем данные
        geojson_data = area.to_geojson()
        
        # Проверяем размер
        if len(geojson_data) > 50 * 1024 * 1024:  # 50 MB лимит Telegram
            await status_msg.edit_text("❌ Файл слишком большой для отправки в Telegram")
            return
        
        # Отправляем как файл
        geojson_bytes = geojson_data.encode('utf-8')
        file_obj = BytesIO(geojson_bytes)
        file_obj.name = f"cadastral_{cad_number.replace(':', '_')}.geojson"
        
        # Удаляем статус и отправляем файл
        await status_msg.delete()
        await update.message.reply_document(
            document=file_obj,
            caption=(
                f"📄 Участок: `{cad_number}`\n"
                f"📏 Формат: GeoJSON\n"
                f"💾 Размер: {len(geojson_bytes) // 1024} KB\n\n"
                "⚡ Открыть в:\n"
                "• QGIS / ArcGIS\n"
                "• geojson.io\n"
                "• GitHub Gist"
            ),
            parse_mode='Markdown'
        )
        
        logger.info(f"✅ Успешно отправлен файл для {cad_number}")
        
    except Exception as e:
        error_detail = str(e)
        logger.error(f"❌ Ошибка для {cad_number}: {error_detail}")
        
        # Пользовательские сообщения об ошибках
        if "не найден" in error_detail.lower() or "404" in error_detail:
            error_msg = "❌ Участок не найден в публичной кадастровой карте."
        elif "таймаут" in error_detail.lower() or "timeout" in error_detail:
            error_msg = "⏳ Таймаут запроса к Росреестру. Попробуйте позже."
        elif "сервис недоступен" in error_detail.lower():
            error_msg = "🚧 Сервис Росреестра временно недоступен."
        else:
            error_msg = f"❌ Ошибка: {error_detail[:100]}..."
        
        try:
            await status_msg.edit_text(error_msg)
        except:
            await update.message.reply_text(error_msg)

async def error_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Обработчик ошибок бота"""
    logger.error(f"Ошибка в боте: {context.error}")
    if update and update.effective_message:
        await update.effective_message.reply_text(
            "⚠️ Произошла внутренняя ошибка бота. Разработчик уже уведомлен."
        )

# === ЗАПУСК БОТА ===
def main():
    """Основная функция запуска бота"""
    logger.info("🚀 Запуск бота...")
    
    # Создаем приложение
    app = Application.builder().token(TOKEN).build()
    
    # Регистрируем обработчики
    app.add_handler(CommandHandler("start", start_command))
    app.add_handler(CommandHandler("help", help_command))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_cadastral_number))
    
    # Обработчик ошибок
    app.add_error_handler(error_handler)
    
    # Запускаем бота
    logger.info("✅ Бот запущен и ожидает сообщений...")
    app.run_polling(
        drop_pending_updates=True,  # Игнорируем сообщения, отправленные пока бот был оффлайн
        allowed_updates=Update.ALL_TYPES
    )

if __name__ == '__main__':
    main()