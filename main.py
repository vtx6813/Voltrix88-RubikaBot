from flask import Flask, request, jsonify
import os
import requests

app = Flask(__name__)

TOKEN = os.environ.get("RUBIKA_TOKEN")
WEBHOOK_URL = "https://voltrix88-rubikabot-1.onrender.com/webhook"

API_URL = f"https://botapi.rubika.ir/v3/{TOKEN}/"

MAIN_MENU = {
"rows": [
{
"buttons": [
{"id": "channels", "type": "Simple", "button_text": "📢 کانال‌ها"},
{"id": "about", "type": "Simple", "button_text": "ℹ️ توضیحات"}
]
}
],
"resize_keyboard": True,
"on_time_keyboard": False
}

BACK_MENU = {
"rows": [
{
"buttons": [
{"id": "back", "type": "Simple", "button_text": "🔙 برگشت"}
]
}
],
"resize_keyboard": True,
"on_time_keyboard": False
}

CHANNEL_MENU = {
"rows": [
{
"buttons": [
{"id": "private", "type": "Simple", "button_text": "👤 ورود به پیوی"}
]
},
{
"buttons": [
{"id": "rubika", "type": "Simple", "button_text": "💬 کانال روبیکا"}
]
},
{
"buttons": [
{"id": "aparat", "type": "Simple", "button_text": "📺 کانال آپارات"}
]
},
{
"buttons": [
{"id": "back", "type": "Simple", "button_text": "🔙 برگشت"}
]
}
],
"resize_keyboard": True,
"on_time_keyboard": False
}

def rubika_request(method, data):
    try:
        response = requests.post(
            API_URL + method,
            json=data,
            timeout=(10, 30)
        )
        response.raise_for_status()
        result = response.json()
        print("Rubika:", result)
        return result

    except requests.exceptions.RequestException as e:
        print("Rubika API Error:", str(e))
        return None

    except ValueError as e:
        print("Rubika JSON Error:", str(e))
        return None

def send_message(chat_id, text, keypad=None):
    data = {
        "chat_id": chat_id,
        "text": text
    }

    if keypad:
        data["chat_keypad"] = keypad
        data["chat_keypad_type"] = "New"

    return rubika_request("sendMessage", data)

def register_webhook():
    if not TOKEN:
        print("ERROR: RUBIKA_TOKEN is missing!")
        return

    try:
        result = rubika_request(
            "updateBotEndpoints",
            {
                "url": WEBHOOK_URL,
                "type": "ReceiveUpdate"
            }
        )
        print("Webhook registration result:", result)

    except Exception as error:
        print("Webhook registration failed:", error)

@app.route("/", methods=["GET"])
def home():
    return "Voltrix88 Rubika Bot is running!"

@app.route("/webhook", methods=["POST"])
def webhook():
    data = request.get_json(silent=True) or {}

    print("Update received:", data)

    update = data.get("update", {})
    message = update.get("new_message", {})

    if not message:
        message = data.get("inline_message", {})
        update = message

    if not message:
        return jsonify({"ok": True})

    chat_id = update.get("chat_id")
    text = (message.get("text") or "").strip()

    if not chat_id:
        return jsonify({"ok": True})

    if text in ["/start", "شروع"]:
        send_message(
            chat_id,
            "🎮 به ربات رسمی Voltrix88 خوش آمدید!\n\n"
            "اینجا می‌تونید به کانال‌های رسمی دسترسی داشته باشید "
            "و با Voltrix88 بیشتر آشنا بشید.\n\n"
            "برای شروع، یکی از دکمه‌های زیر رو بزنید! 🚀",
            MAIN_MENU
        )

    elif text in ["ℹ️ توضیحات", "about"]:
        send_message(
            chat_id,
            "ℹ️ درباره Voltrix88\n\n"
            "Voltrix88 یک استریمر و آپاراتر است که محتوای سرگرم‌کننده تولید می‌کند. 🎮\n\n"
            "⏰ زمان انتشار ویدیوها:\n"
            "جمعه‌های تابستان، ساعت ۱۰ شب 🌙\n\n"
            "⏰ زمان شروع استریم‌ها:\n"
            "متغیر\n\n"
            "از همراهی شما ممنونیم ❤️",
            BACK_MENU
        )

    elif text in ["📢 کانال‌ها", "channels"]:
        send_message(
            chat_id,
            "📢 کانال‌های رسمی Voltrix88\n\n"
            "برای دنبال‌کردن اخبار، ویدیوها و استریم‌ها، "
            "از راه‌های ارتباطی زیر استفاده کنید. ❤️\n\n"
            "👤 پیوی:\n@voltrix88\n\n"
            "💬 کانال روبیکا:\n@voltrix88official\n\n"
            "📺 کانال آپارات:\naparat.com/voltrix88",
            CHANNEL_MENU
        )

    elif text in ["👤 ورود به پیوی", "private"]:
        send_message(chat_id, "👤 ورود به پیوی:\nhttps://rubika.ir/voltrix88")

    elif text in ["💬 کانال روبیکا", "rubika"]:
        send_message(chat_id, "💬 کانال روبیکا:\nhttps://rubika.ir/voltrix88official")

    elif text in ["📺 کانال آپارات", "aparat"]:
        send_message(chat_id, "📺 کانال آپارات:\nhttps://aparat.com/voltrix88")

    elif text in ["🔙 برگشت", "back"]:
        send_message(
            chat_id,
            "🏠 منوی اصلی Voltrix88",
            MAIN_MENU
        )

    return jsonify({"ok": True})

if TOKEN:
    register_webhook()
else:
    print("RUBIKA_TOKEN is not configured!")

if __name__ == "__main__":
    app.run(
        host="0.0.0.0",
        port=int(os.environ.get("PORT", 10000))
    )
