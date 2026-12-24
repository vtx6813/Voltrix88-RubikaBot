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
# دکمه‌های شیشه‌ای زیر پیام (Inline Keypad)
# ---------------------------------------------------------
MAIN_INLINE_KEYPAD = {
    "rows": [
        {
            "buttons": [
                {"id": "channels", "type": "Simple", "button_text": "کانال‌های رسمی"},
                {"id": "about", "type": "Simple", "button_text": "درباره Voltrix88"},
            ]
        }
    ]
}

BACK_INLINE_KEYPAD = {
    "rows": [
        {
            "buttons": [
                {"id": "back", "type": "Simple", "button_text": "بازگشت به منوی اصلی"}
            ]
        }
    ]
}

CHANNEL_INLINE_KEYPAD = {
    "rows": [
        {
            "buttons": [
                {"id": "private", "type": "Simple", "button_text": "ارتباط مستقیم"},
                {"id": "rubika", "type": "Simple", "button_text": "کانال روبیکا"},
            ]
        },
        {
            "buttons": [
                {"id": "aparat", "type": "Simple", "button_text": "کانال آپارات"},
                {"id": "back", "type": "Simple", "button_text": "منوی اصلی"},
            ]
        },
    ]
}


# ---------------------------------------------------------
# قالب متنی رسمی و تمیز
# ---------------------------------------------------------
def format_message(title: str, lines: list[str], note: str = "") -> str:
    parts = [title, "────────────────────", *lines]
    if note:
        parts.extend(["────────────────────", note])
    return "\n".join(parts)


# ---------------------------------------------------------
# کش جلوگیری از پردازش تکراری پیام‌های متنی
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
rubika_semaphore = threading.Semaphore(3)
_webhook_registered = False
_webhook_started = False
_webhook_lock = threading.Lock()


def rubika_request(method: str, data: dict, allow_retry: bool = False):
    if not TOKEN:
        print("ERROR: RUBIKA_TOKEN is missing!")
        return None

    attempts = 3 if allow_retry else 1
    with rubika_semaphore:
        for attempt in range(1, attempts + 1):
            try:
                response = http_session.post(
                    API_URL + method,
                    json=data,
                    timeout=(10, 30),
                )
                response.raise_for_status()
                result = response.json()
                if method == "sendMessage":
                    print("sendMessage result:", result)
                else:
                    print(f"Rubika ({method}):", result)
                return result
            except requests.exceptions.RequestException as e:
                print(f"Rubika API Error [{method}] ({attempt}/{attempts}):", str(e))
                if attempt < attempts:
                    time.sleep(1.5 * attempt)
                else:
                    return None
            except ValueError as e:
                print(f"Rubika JSON Error [{method}]:", str(e))
                return None


def send_message(chat_id: str, text: str, inline_keypad=None):
    payload = {
        "chat_id": chat_id,
        "text": text,
        "chat_keypad_type": "Removed",
    }
    if inline_keypad:
        payload["inline_keypad"] = inline_keypad

    result = rubika_request("sendMessage", payload, allow_retry=False)

    # اگر سرور مقدار chat_keypad_type را رد کرد، یک بار بدون آن ارسال کن
    if isinstance(result, dict) and result.get("status") != "OK":
        fallback_payload = {"chat_id": chat_id, "text": text}
        if inline_keypad:
            fallback_payload["inline_keypad"] = inline_keypad
        print("Retrying sendMessage without chat_keypad_type...")
        return rubika_request("sendMessage", fallback_payload, allow_retry=False)
    return result


def register_webhook_if_requested():
    global _webhook_registered
    if not TOKEN:
        return
    if os.environ.get("RUN_WEBHOOK_REGISTER") != "1":
        return

    with _webhook_lock:
        if _webhook_registered:
            return
        result = rubika_request(
            "updateBotEndpoints",
            {"url": WEBHOOK_URL, "type": "ReceiveUpdate"},
            allow_retry=True,
        )
        data_status = (
            (result.get("data") or {}).get("status")
            if isinstance(result, dict)
            else None
        )
        if isinstance(result, dict) and result.get("status") == "OK" and data_status == "Done":
            _webhook_registered = True
            print("Webhook registered successfully.")
        else:
            print("Webhook registration skipped/rejected:", result)


def schedule_webhook_registration():
    global _webhook_started
    if not TOKEN or os.environ.get("RUN_WEBHOOK_REGISTER") != "1":
        return
    with _webhook_lock:
        if _webhook_started or _webhook_registered:
            return
        _webhook_started = True
    threading.Thread(target=register_webhook_if_requested, daemon=True).start()


# ---------------------------------------------------------
# استخراج پیام و کلیک دکمه شیشه‌ای
# ---------------------------------------------------------
BUTTON_KEYS = {"button_id", "callback_data", "callback_id", "action_id"}


def find_button_id(obj):
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in BUTTON_KEYS and isinstance(v, (str, int)) and str(v).strip():
                return str(v).strip()
        for v in obj.values():
            found = find_button_id(v)
            if found:
                return found
    elif isinstance(obj, list):
        for item in obj:
            found = find_button_id(item)
            if found:
                return found
    return None


def extract_event(data: dict) -> tuple[str | None, str | None, str, str | None, bool]:
    update = data.get("update") if isinstance(data.get("update"), dict) else {}
    inline = (
        data.get("inline_message")
        if isinstance(data.get("inline_message"), dict)
        else (update.get("inline_message") if isinstance(update.get("inline_message"), dict) else {})
    )
    message = update.get("new_message") if isinstance(update.get("new_message"), dict) else {}

    is_inline_click = bool(inline)
    source = inline or message or update

    chat_id = (
        inline.get("chat_id")
        or update.get("chat_id")
        or message.get("chat_id")
    )
    message_id = (
        inline.get("message_id")
        or message.get("message_id")
        or update.get("message_id")
    )

    button_id = None
    for container in (inline, message, update, data):
        if not isinstance(container, dict):
            continue
        for aux_key in ("aux_data", "aux"):
            aux = container.get(aux_key)
            if isinstance(aux, dict):
                bid = find_button_id(aux)
                if bid:
                    button_id = bid
                    break
        if button_id:
            break

    if not button_id:
        button_id = find_button_id(inline) or find_button_id(data)

    text = (
        source.get("text")
        or message.get("text")
        or update.get("text")
        or ""
    ).strip()

    return (
        str(chat_id) if chat_id is not None else None,
        str(message_id) if message_id is not None else None,
        text,
        str(button_id).strip() if button_id else None,
        is_inline_click,
    )


# ---------------------------------------------------------
# پردازش آپدیت‌ها
# ---------------------------------------------------------
def handle_update(data: dict):
    chat_id, message_id, text, button_id, is_inline_click = extract_event(data)
    if not chat_id:
        print("No chat_id in update:", data)
        return

    if not is_inline_click and not button_id and is_duplicate_message(message_id):
        return

    action = (button_id or text or "").strip()
    normalized = action.lower()
    print(
        "Parsed action:", repr(action),
        "| inline:", is_inline_click,
        "| button_id:", repr(button_id),
        "| text:", repr(text),
    )

    if normalized in ["/start", "start", "شروع"]:
        msg = format_message(
            "ربات رسمی Voltrix88",
            [
                "به درگاه رسمی Voltrix88 خوش آمدید.",
                "از طریق دکمه‌های زیر می‌توانید به کانال‌ها و اطلاعات برنامه دسترسی داشته باشید.",
            ],
            "برای ادامه یکی از گزینه‌ها را انتخاب کنید.",
        )
        send_message(chat_id, msg, inline_keypad=MAIN_INLINE_KEYPAD)

    elif action in ["about", "درباره Voltrix88", "✦ توضیحات", "ℹ️ توضیحات"]:
        msg = format_message(
            "درباره Voltrix88",
            [
                "Voltrix88 تولیدکننده محتوای سرگرم‌کننده، استریمر و آپاراتر است.",
                "زمان انتشار ویدیوها: جمعه‌های تابستان، ساعت ۲۲:۰۰",
                "زمان پخش استریم‌ها: متغیر و اعلام‌شده در کانال‌ها",
            ],
            "سپاس از همراهی شما.",
        )
        send_message(chat_id, msg, inline_keypad=BACK_INLINE_KEYPAD)

    elif action in ["channels", "کانال‌های رسمی", "◈ کانال‌ها", "📢 کانال‌ها"]:
        msg = format_message(
            "کانال‌های رسمی Voltrix88",
            [
                "ارتباط مستقیم: @voltrix88",
                "کانال روبیکا: @voltrix88official",
                "کانال آپارات: aparat.com/voltrix88",
            ],
            "برای دسترسی سریع از دکمه‌های زیر استفاده کنید.",
        )
        send_message(chat_id, msg, inline_keypad=CHANNEL_INLINE_KEYPAD)

    elif action in ["private", "ارتباط مستقیم", "◇ ورود به پیوی", "👤 ورود به پیوی", "◇ پیوی"]:
        msg = format_message(
            "ارتباط مستقیم",
            ["https://rubika.ir/voltrix88"],
        )
        send_message(chat_id, msg, inline_keypad=CHANNEL_INLINE_KEYPAD)

    elif action in ["rubika", "کانال روبیکا", "◈ کانال روبیکا", "💬 کانال روبیکا", "◈ روبیکا"]:
        msg = format_message(
            "کانال رسمی روبیکا",
            ["https://rubika.ir/voltrix88official"],
        )
        send_message(chat_id, msg, inline_keypad=CHANNEL_INLINE_KEYPAD)

    elif action in ["aparat", "کانال آپارات", "▷ کانال آپارات", "📺 کانال آپارات", "▷ آپارات"]:
        msg = format_message(
            "کانال رسمی آپارات",
            ["https://aparat.com/voltrix88"],
        )
        send_message(chat_id, msg, inline_keypad=CHANNEL_INLINE_KEYPAD)

    elif action in ["back", "بازگشت به منوی اصلی", "منوی اصلی", "⇠ بازگشت به منو", "🔙 برگشت", "⇠ منو"]:
        msg = format_message(
            "منوی اصلی",
            ["لطفاً بخش موردنظر خود را انتخاب کنید."],
        )
        send_message(chat_id, msg, inline_keypad=MAIN_INLINE_KEYPAD)

    elif normalized == "/ping":
        send_message(chat_id, "وضعیت سرویس: فعال و در دسترس")

    else:
        msg = format_message(
            "پیام ثبت شد",
            [
                "دستور واردشده در فهرست فرمان‌های فعال نیست.",
                "برای مشاهده منو از دکمه‌ها یا دستور /start استفاده کنید.",
            ],
        )
        send_message(chat_id, msg, inline_keypad=MAIN_INLINE_KEYPAD)


# ---------------------------------------------------------
# Routes
# ---------------------------------------------------------
@app.route("/", methods=["GET", "HEAD"])
def home():
    if request.method == "HEAD":
        return "", 200
    return "Voltrix88 Rubika Bot is running!"


@app.route("/webhook", methods=["POST", "HEAD"])
def webhook():
    if request.method == "HEAD":
        return "", 200

    data = request.get_json(silent=True) or {}
    update = data.get("update") if isinstance(data.get("update"), dict) else {}
    has_inline = isinstance(data.get("inline_message"), dict) or isinstance(update.get("inline_message"), dict)

    if update.get("type") == "RemovedMessage" and not has_inline:
        return jsonify({"ok": True})

    print("Update received:", data)
    threading.Thread(target=handle_update, args=(data,), daemon=True).start()
    return jsonify({"ok": True})


schedule_webhook_registration()

if __name__ == "__main__":
    register_webhook_if_requested()
    app.run(
        host="0.0.0.0",
        port=int(os.environ.get("PORT", 10000)),
    )
