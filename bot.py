import os
from dotenv import load_dotenv
from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes
from telegram.request import HTTPXRequest

load_dotenv()
TOKEN = os.getenv("BOT_TOKEN")

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("Baga nagaan dhuftan! Waldaa Silaase Wirtuu Walisoo - Yaa'ii Mooraa.")

def main():
    if not TOKEN:
        print("BOT_TOKEN .env keessa hin jiru!")
        return

    request = HTTPXRequest(
        connect_timeout=60,
        read_timeout=60,
        write_timeout=60,
        pool_timeout=60
    )

    app = Application.builder().token(TOKEN).request(request).build()
    app.add_handler(CommandHandler("start", start))

    print("Bot started successfully!")
    app.run_polling()

if __name__ == "__main__":
    main()