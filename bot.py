import asyncio
import logging
import os
from typing import Dict, Optional

import nest_asyncio

from telegram import Update, Message
from telegram.ext import (
    Application,
    AIORateLimiter,
    ApplicationBuilder,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)


# ------------------------------------------------------------------------------
# تنظیمات لاگ‌گیری
# ------------------------------------------------------------------------------
logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)


# ------------------------------------------------------------------------------
# متغیرهای محیطی و ثابت‌ها
# ------------------------------------------------------------------------------
BOT_TOKEN = os.getenv("BOT_TOKEN")
ADMIN_ID_RAW = os.getenv("ADMIN_ID")

if BOT_TOKEN is None:
    raise RuntimeError(
        "Environment variable 'BOT_TOKEN' تعریف نشده است. "
        "لطفاً قبل از اجرای ربات آن را تنظیم کنید."
    )

if ADMIN_ID_RAW is None:
    raise RuntimeError(
        "Environment variable 'ADMIN_ID' تعریف نشده است. "
        "این مقدار باید آیدی عددی تلگرام ادمین باشد."
    )

try:
    ADMIN_ID = int(ADMIN_ID_RAW)
except ValueError as exc:
    raise RuntimeError(
        "Environment variable 'ADMIN_ID' باید یک عدد صحیح باشد (آیدی عددی ادمین)."
    ) from exc


# ------------------------------------------------------------------------------
# ساختارهای درون‌حافظه‌ای برای نگه‌داری وضعیت
# ------------------------------------------------------------------------------
# نگه‌داری از این که چه کاربرانی قبلاً /start ارسال کرده‌اند
started_users: set[int] = set()

# نگه‌داری نگاشت از پیام‌های ارسال‌شده به ادمین -> کاربر اصلی
# کلید: message_id پیامی که در چت ادمین ارسال شده
# مقدار: chat_id کاربر اصلی
admin_reply_map: Dict[int, int] = {}


# ------------------------------------------------------------------------------
# هندلرهای دستورات
# ------------------------------------------------------------------------------
async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """
    پیام خوش‌آمدگویی برای کاربران.
    از اسپم /start جلوگیری می‌کند (پیام اول مفصل، دفعات بعد کوتاه).
    """
    if update.effective_user is None or update.effective_chat is None:
        return

    user_id = update.effective_user.id
    chat_id = update.effective_chat.id

    # پیام اول
    if user_id not in started_users:
        started_users.add(user_id)
        text = (
            "سلام 👋\n\n"
            "اینجا یک صندوق پیام کاملاً ناشناس برای ارتباط با ادمین است.\n\n"
            "هر چیزی دلت خواست می‌تونی اینجا برامون بفرستی:\n"
            "• نظر، پیشنهاد، انتقاد\n"
            "• درددل، تجربه شخصی، بازخورد محتوا\n"
            "• هر حرفی که ترجیح می‌دی اسمت پایش نباشه\n\n"
            "هویتت برای ادمین قابل مشاهده نیست و پیام‌هات فقط توسط ادمین اصلی "
            "دیده و مدیریت می‌شود.\n\n"
            "هر نوع پیامی (متن، ویس، عکس، ویدیو، فایل و...) بفرست؛ "
            "وقتی لازم باشد، ادمین از همین‌جا ناشناس بهت پاسخ می‌دهد. ✅"
        )
    else:
        # دفعات بعد /start
        text = (
            "صندوق ناشناس فعاله ✅\n"
            "هر زمان آماده بودی، همین‌جا پیامت رو برامون بفرست."
        )

    try:
        await context.bot.send_message(chat_id=chat_id, text=text)
    except Exception as e:
        logger.exception("خطا در ارسال پاسخ /start: %s", e)


# ------------------------------------------------------------------------------
# منطق ارسال پیام کاربر به ادمین
# ------------------------------------------------------------------------------
async def forward_anonymous_to_admin(message: Message, context: ContextTypes.DEFAULT_TYPE) -> None:
    """
    هر نوع پیام غیر دستوری را از کاربر دریافت کرده و ناشناس برای ادمین ارسال می‌کند.
    برای حفظ ناشناس بودن، پیام را فوروارد نمی‌کنیم بلکه کپی می‌کنیم.
    """
    if message.chat.id == ADMIN_ID:
        # پیام‌های خود ادمین در این هندلر پردازش نمی‌شوند
        return

    try:
        # توضیح متنی کوتاه برای ادمین (شناسه داخلی گفت‌وگو)
        header_text = (
            "پیام جدید ناشناس دریافت شد ✅\n"
            "برای پاسخ، روی همین پیام ریپلای بزن.\n\n"
            "شناسه داخلی کاربر: "
            f"`{message.chat.id}` (فقط برای استفاده سیستمی، به کاربر نمایش داده نمی‌شود)"
        )
        await context.bot.send_message(chat_id=ADMIN_ID, text=header_text, parse_mode="Markdown")

        # پیام اصلی را بدون اطلاعات هویتی به ادمین کپی می‌کنیم
        sent: Message = await message.copy(chat_id=ADMIN_ID)

        # نگاشت message_id در چت ادمین به chat_id کاربر
        admin_reply_map[sent.message_id] = message.chat.id

    except Exception as e:
        logger.exception("خطا در ارسال پیام ناشناس به ادمین: %s", e)
        try:
            await message.reply_text(
                "یه مشکلی سمت سرور پیش اومده و الان نتونستم پیامت رو ثبت کنم. "
                "چند دقیقه دیگه دوباره امتحان کن 🙏"
            )
        except Exception:
            # اگر حتی نتوانستیم به کاربر اطلاع بدهیم، فقط لاگ می‌گیریم
            logger.exception("خطا در ارسال پیام خطا به کاربر.")


async def user_message_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """
    هندلر کلیه پیام‌های غیر دستوری کاربران.
    """
    if update.effective_message is None:
        return

    message = update.effective_message

    # اگر پیام از سمت ادمین است، در این هندلر چیزی انجام نمی‌دهیم
    if update.effective_user and update.effective_user.id == ADMIN_ID:
        return

    await forward_anonymous_to_admin(message, context)


# ------------------------------------------------------------------------------
# منطق پاسخ ادمین به کاربران
# ------------------------------------------------------------------------------
async def admin_reply_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """
    وقتی ادمین روی پیامی که از صندوق ناشناس آمده ریپلای می‌کند، پاسخ به کاربر اصلی ارسال می‌شود.
    اگر پیام ریپلای نباشد یا در نگاشت ما وجود نداشته باشد، نادیده گرفته می‌شود.
    """
    if update.effective_user is None or update.effective_message is None:
        return

    user_id = update.effective_user.id
    message = update.effective_message

    # فقط پیام‌های ادمین
    if user_id != ADMIN_ID:
        return

    # باید حتماً ریپلای به یک پیام صندوق باشد
    replied: Optional[Message] = message.reply_to_message
    if replied is None:
        # پیام خارج از کانتکست؛ نادیده گرفته می‌شود
        return

    target_user_id = admin_reply_map.get(replied.message_id)
    if target_user_id is None:
        # پیامی که به آن ریپلای شده در نگاشت وجود ندارد
        # (شاید قدیمی / ریست سرور / پیام غیرمجاز) -> نادیده می‌گیریم
        return

    try:
        # پاسخ ادمین را عیناً برای کاربر ارسال می‌کنیم
        sent = await message.copy(
            chat_id=target_user_id,
        )

        # به کاربر توضیح می‌دهیم که این پیام از طرف ادمین است
        try:
            await sent.reply_text(
                "این پیام از طرف ادمین برات ارسال شده ✅\n"
                "اگه خواستی دوباره برامون بنویسی، همینجا پیامت رو بفرست."
            )
        except Exception:
            logger.exception("خطا در ارسال پیام توضیحی به کاربر.")

    except Exception as e:
        logger.exception("خطا در ارسال پاسخ ادمین به کاربر: %s", e)
        try:
            await message.reply_text(
                "نتونستم این پاسخ رو به کاربر برسونم. شاید کاربر ربات رو بلاک کرده باشه "
                "یا خطایی سمت سرور رخ داده باشه."
            )
        except Exception:
            logger.exception("خطا در ارسال پیام خطا برای ادمین.")


# ------------------------------------------------------------------------------
# خطای کلی ربات
# ------------------------------------------------------------------------------
async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    """
    هندلر کلی خطاها. خطا را لاگ می‌کند تا در آینده بررسی شود.
    """
    logger.error("خطا در آپدیت %s: %s", update, context.error, exc_info=context.error)


# ------------------------------------------------------------------------------
# تابع main و اجرای ربات
# ------------------------------------------------------------------------------
async def main() -> None:
    """
    نقطه شروع برنامه. ربات را با Long Polling اجرا می‌کند.
    """
    application: Application = (
        ApplicationBuilder()
        .token(BOT_TOKEN)
        .rate_limiter(AIORateLimiter())
        .build()
    )

    # ثبت هندلرها
    application.add_handler(CommandHandler("start", start_command))

    # پیام‌های ادمین برای ریپلای به کاربران (همه انواع پیام، به جز دستورات)
    application.add_handler(
        MessageHandler(
            filters.Chat(ADMIN_ID) & ~filters.COMMAND,
            admin_reply_handler,
        )
    )

    # پیام‌های همه کاربران (به جز ادمین) – همه انواع پیام غیر دستوری
    application.add_handler(
        MessageHandler(
            ~filters.Chat(ADMIN_ID) & ~filters.COMMAND,
            user_message_handler,
        )
    )

    # هندلر کلی خطا
    application.add_error_handler(error_handler)

    # اجرای Long Polling
    logger.info("ربات با موفقیت راه‌اندازی شد و در حال گوش‌دادن است...")
    await application.run_polling(
        allowed_updates=Update.ALL_TYPES,
        drop_pending_updates=True,
    )


if __name__ == "__main__":
    nest_asyncio.apply()
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        logger.info("ربات متوقف شد.")

