import os
import threading
import time
from collections import OrderedDict
from flask import Flask, request, jsonify
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

app = Flask(__name__)

TOKEN = os.environ.get("RUBIKA_TOKEN")
WEBHOOK_URL = "https://voltrix88-rubikabot-1.onrender.com/webhook"
API_URL = f"https://botapi.rubika.ir/v3/{TOKEN}/" if TOKEN else ""

# ---------------------------------------------------------
# فقط دکمه‌های شیشه‌ای زیر پیام (Inline Keypad)
# ---------------------------------------------------------
MAIN_INLINE_KEYPAD = {
    "rows": [
        {
            "buttons": [
                {"id": "channels", "type": "Simple", "button_text": "◈ کانال‌ها"},
                {"id": "about", "type": "Simple", "button_text": "✦ توضیحات"},
            ]
        }
    ]
}

BACK_INLINE_KEYPAD = {
    "rows": [
        {
            "buttons": [
                {"id": "back", "type": "Simple", "button_text": "⇠ بازگشت به منو"}
            ]
        }
    ]
}

CHANNEL_INLINE_KEYPAD = {
    "rows": [
        {
            "buttons": [
                {"id": "private", "type": "Simple", "button_text": "◇ پیوی"},
                {"id": "rubika", "type": "Simple", "button_text": "◈ روبیکا"},
            ]
        },
        {
            "buttons": [
                {"id": "aparat", "type": "Simple", "button_text": "▷ آپارات"},
                {"id": "back", "type": "Simple", "button_text": "⇠ منو"},
            ]
        },
    ]
}


# ---------------------------------------------------------
# قالب شیشه‌ای (Glass Card) برای پیام‌ها
# ---------------------------------------------------------
def glass_card(badge: str, title: str, lines: list[str], footer: str = "") -> str:
    formatted_lines = []
    for line in lines:
        if line == "---":
            formatted_lines.append("│ · · · · · · · · · · · · · · · │")
        else:
            formatted_lines.append(f"│ {line}")

    body = "\n".join(formatted_lines)
    top = f"╭ {badge}  {title}\n├───────────────────────────────"
    bottom = "╰───────────────────────────────"
    if footer:
        bottom = f"├───────────────────────────────\n╰ ✧ {footer}"

    return f"{top}\n{body}\n{bottom}"


# ---------------------------------------------------------
# کش جلوگیری از پردازش تکراری پیام‌های متنی (Deduplication)
# ---------------------------------------------------------
SEEN_MAX = 2000
SEEN_TTL_SECONDS = 300
_seen_messages: OrderedDict[str, float] = OrderedDict()
_seen_lock = threading.Lock()


def is_duplicate_message(message_id: str | None) -> bool:
    if not message_id:
        return False
    now = time.time()
    with _seen_lock:
        expired = [k for k, ts in _seen_messages.items() if now - ts > SEEN_TTL_SECONDS]
        for k in expired:
            _seen_messages.pop(k, None)

        if message_id in _seen_messages:
            return True

        _seen_messages[message_id] = now
        _seen_messages.move_to_end(message_id)
        while len(_seen_messages) > SEEN_MAX:
            _seen_messages.popitem(last=False)
    return False


# ---------------------------------------------------------
# کلاینت HTTP امن (بدون Retry خودکار روی POST)
# ---------------------------------------------------------
def build_session() -> requests.Session:
    retry = Retry(
        total=2,
        backoff_factor=1.0,
        status_forcelist=[429, 502, 503, 504],
        allowed_methods=["GET"],
        raise_on_status=False,
    )
    adapter = HTTPAdapter(max_retries=retry)
    session = requests.Session()
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return session


http_session = build_session()
_webhook_registered = False
_webhook_lock = threading.Lock()


def rubika_request(method: str, data: dict, allow_retry: bool = False):
    if not TOKEN:
        print("ERROR: RUBIKA_TOKEN is missing!")
        return None

    attempts = 3 if allow_retry else 1
    for attempt in range(1, attempts + 1):
        try:
            response = http_session.post(
                API_URL + method,
                json=data,
                timeout=(10, 30),
            )
            response.raise_for_status()
            result = response.json()
            print("Rubika:", result)
            return result
        except requests.exceptions.RequestException as e:
            print(f"Rubika API Error (attempt {attempt}/{attempts}):", str(e))
            if attempt < attempts:
                time.sleep(1.5 * attempt)
            else:
                return None
        except ValueError as e:
            print("Rubika JSON Error:", str(e))
            return None


def send_message(chat_id: str, text: str, inline_keypad=None):
    payload = {"chat_id": chat_id, "text": text}
    if inline_keypad:
        payload["inline_keypad"] = inline_keypad
    return rubika_request("sendMessage", payload, allow_retry=False)


def register_webhook_once():
    global _webhook_registered
    if not TOKEN:
        print("RUBIKA_TOKEN is not configured!")
        return
    if os.environ.get("SKIP_WEBHOOK_REGISTER") == "1":
        return

    with _webhook_lock:
        if _webhook_registered:
            return
        result = rubika_request(
            "updateBotEndpoints",
            {"url": WEBHOOK_URL, "type": "ReceiveUpdate"},
            allow_retry=True,
        )
        print("Webhook registration result:", result)
        if isinstance(result, dict) and result.get("status") == "OK":
            _webhook_registered = True


# ---------------------------------------------------------
# استخراج امن اطلاعات پیام و کلیک دکمه شیشه‌ای
# ---------------------------------------------------------
def extract_event(data: dict) -> tuple[str | None, str | None, str, str | None]:
    update = data.get("update") or {}
    chat_id = update.get("chat_id")
    message = update.get("new_message") or {}
    button_id = None

    aux_data = message.get("aux_data") or {}
    if isinstance(aux_data, dict):
        button_id = aux_data.get("button_id")

    inline = data.get("inline_message")
    if isinstance(inline, dict):
        chat_id = inline.get("chat_id") or chat_id
        button_id = inline.get("button_id") or button_id
        inline_aux = inline.get("aux_data") or {}
        if isinstance(inline_aux, dict):
            button_id = inline_aux.get("button_id") or button_id
        if not message:
            message = inline

    if not button_id and isinstance(update.get("button_id"), str):
        button_id = update.get("button_id")

    message_id = message.get("message_id")
    text = (message.get("text") or "").strip()

    return (
        str(chat_id) if chat_id is not None else None,
        str(message_id) if message_id is not None else None,
        text,
        str(button_id).strip() if button_id else None,
    )


# ---------------------------------------------------------
# پردازش آپدیت‌ها
# ---------------------------------------------------------
def handle_update(data: dict):
    chat_id, message_id, text, button_id = extract_event(data)
    if not chat_id:
        return

    # فقط پیام‌های متنی عادی deduplicate می‌شوند؛ کلیک دکمه‌ها رد نمی‌شوند
    if not button_id and is_duplicate_message(message_id):
        print("Duplicate message ignored:", message_id)
        return

    action = button_id or text

    if action in ["/start", "شروع"]:
        msg = glass_card(
            badge="◈",
            title="Voltrix88 Glass Hub",
            lines=[
                "به ربات رسمی Voltrix88 خوش آمدید!",
                "دسترسی سریع به کانال‌ها و اطلاعات استریم",
                "---",
                "برای شروع یکی از دکمه‌های زیر را بزنید.",
            ],
            footer="نسخه شیشه‌ای • آماده خدمت",
        )
        send_message(chat_id, msg, inline_keypad=MAIN_INLINE_KEYPAD)

    elif action in ["about", "✦ توضیحات", "ℹ️ توضیحات"]:
        msg = glass_card(
            badge="✦",
            title="درباره Voltrix88",
            lines=[
                "استریمر و آپاراتر محتوای سرگرم‌کننده",
                "---",
                "⏰ انتشار ویدیوها: جمعه‌های تابستان، ساعت ۱۰ شب",
                "⏰ شروع استریم‌ها: متغیر",
                "---",
                "از همراهی شما ممنونیم ❤️",
            ],
            footer="اطلاعات رسمی",
        )
        send_message(chat_id, msg, inline_keypad=BACK_INLINE_KEYPAD)

    elif action in ["channels", "◈ کانال‌ها", "📢 کانال‌ها"]:
        msg = glass_card(
            badge="◈",
            title="کانال‌های رسمی",
            lines=[
                "◇ پیوی: @voltrix88",
                "◈ روبیکا: @voltrix88official",
                "▷ آپارات: aparat.com/voltrix88",
            ],
            footer="دکمه‌های شیشه‌ای زیر را بزنید",
        )
        send_message(chat_id, msg, inline_keypad=CHANNEL_INLINE_KEYPAD)

    elif action in ["private", "◇ ورود به پیوی", "👤 ورود به پیوی", "◇ پیوی"]:
        msg = glass_card(
            badge="◇",
            title="ارتباط مستقیم",
            lines=["https://rubika.ir/voltrix88"],
            footer="پیوی رسمی",
        )
        send_message(chat_id, msg, inline_keypad=CHANNEL_INLINE_KEYPAD)

    elif action in ["rubika", "◈ کانال روبیکا", "💬 کانال روبیکا", "◈ روبیکا"]:
        msg = glass_card(
            badge="◈",
            title="کانال روبیکا",
            lines=["https://rubika.ir/voltrix88official"],
            footer="آخرین اخبار و اطلاع‌رسانی",
        )
        send_message(chat_id, msg, inline_keypad=CHANNEL_INLINE_KEYPAD)

    elif action in ["aparat", "▷ کانال آپارات", "📺 کانال آپارات", "▷ آپارات"]:
        msg = glass_card(
            badge="▷",
            title="کانال آپارات",
            lines=["https://aparat.com/voltrix88"],
            footer="ویدیوها و هایلایت‌ها",
        )
        send_message(chat_id, msg, inline_keypad=CHANNEL_INLINE_KEYPAD)

    elif action in ["back", "⇠ بازگشت به منو", "🔙 برگشت", "⇠ منو"]:
        msg = glass_card(
            badge="⌂",
            title="منوی اصلی",
            lines=["یکی از بخش‌های زیر را انتخاب کنید."],
        )
        send_message(chat_id, msg, inline_keypad=MAIN_INLINE_KEYPAD)

    else:
        msg = glass_card(
            badge="◎",
            title="دستور ناشناخته",
            lines=[
                "پیام شما دریافت شد، اما دستور معادلی پیدا نشد.",
                "برای بازگشت به منو از دکمه‌ها یا /start استفاده کنید.",
            ],
        )
        send_message(chat_id, msg, inline_keypad=MAIN_INLINE_KEYPAD)


# ---------------------------------------------------------
# Routes
# ---------------------------------------------------------
@app.route("/", methods=["GET"])
def home():
    return "Voltrix88 Rubika Bot is running!"


@app.route("/webhook", methods=["POST"])
def webhook():
    data = request.get_json(silent=True) or {}
    print("Update received:", data)
    threading.Thread(target=handle_update, args=(data,), daemon=True).start()
    return jsonify({"ok": True})


@app.before_request
def ensure_webhook():
    if not _webhook_registered and TOKEN:
        register_webhook_once()


if __name__ == "__main__":
    register_webhook_once()
    app.run(
        host="0.0.0.0",
        port=int(os.environ.get("PORT", 10000)),
    )
