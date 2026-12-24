import os
import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from flask import Flask, request, jsonify
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

app = Flask(__name__)

TOKEN = os.environ.get("RUBIKA_TOKEN")
WEBHOOK_URL = "https://voltrix88-rubikabot-1.onrender.com/webhook"
API_URL = f"https://botapi.rubika.ir/v3/{TOKEN}/" if TOKEN else ""

EXECUTOR = ThreadPoolExecutor(max_workers=4)
RUBIKA_SEMAPHORE = threading.Semaphore(2)


# ---------------------------------------------------------
# چیدمان دکمه‌های شیشه‌ای (فقط inline_keypad)
# ---------------------------------------------------------
def keypad_main():
    return {
        "rows": [
            {
                "buttons": [
                    {"id": "channels", "type": "Simple", "button_text": "کانال‌های رسمی"},
                    {"id": "about", "type": "Simple", "button_text": "درباره Voltrix88"},
                ]
            }
        ]
    }


def keypad_channels():
    return {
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


def keypad_back():
    return {
        "rows": [
            {
                "buttons": [
                    {"id": "back", "type": "Simple", "button_text": "بازگشت به منوی اصلی"}
                ]
            }
        ]
    }


# ---------------------------------------------------------
# کش جلوگیری از پردازش تکراری پیام‌های متنی
# ---------------------------------------------------------
_SEEN: OrderedDict[str, float] = OrderedDict()
_SEEN_LOCK = threading.Lock()


def seen_before(msg_id: str | None) -> bool:
    if not msg_id:
        return False
    now = time.time()
    with _SEEN_LOCK:
        for k in [k for k, ts in _SEEN.items() if now - ts > 300]:
            _SEEN.pop(k, None)
        if msg_id in _SEEN:
            return True
        _SEEN[msg_id] = now
        _SEEN.move_to_end(msg_id)
        while len(_SEEN) > 2000:
            _SEEN.popitem(last=False)
    return False


# ---------------------------------------------------------
# کلاینت HTTP
# ---------------------------------------------------------
def make_session() -> requests.Session:
    retry = Retry(
        total=2,
        backoff_factor=1.0,
        status_forcelist=[429, 502, 503, 504],
        allowed_methods=["GET"],
        raise_on_status=False,
    )
    adapter = HTTPAdapter(max_retries=retry)
    s = requests.Session()
    s.mount("https://", adapter)
    s.mount("http://", adapter)
    return s


HTTP = make_session()
_WEBHOOK_DONE = False
_WEBHOOK_LOCK = threading.Lock()


def call_rubika(method: str, payload: dict, allow_retry: bool = False):
    if not TOKEN:
        print("ERROR: RUBIKA_TOKEN is missing")
        return None
    attempts = 3 if allow_retry else 1
    with RUBIKA_SEMAPHORE:
        for i in range(1, attempts + 1):
            try:
                r = HTTP.post(API_URL + method, json=payload, timeout=(10, 30))
                r.raise_for_status()
                res = r.json()
                print(f"Rubika [{method}]:", res.get("status") if isinstance(res, dict) else res)
                return res
            except Exception as e:
                print(f"Rubika ERR [{method}] ({i}/{attempts}):", e)
                if i < attempts:
                    time.sleep(1.5 * i)
    return None


def send_card(chat_id: str, title: str, lines: list[str], keypad=None, note: str = ""):
    parts = [title, "────────────────────", *lines]
    if note:
        parts.extend(["────────────────────", note])
    payload = {"chat_id": chat_id, "text": "\n".join(parts)}
    if keypad:
        payload["inline_keypad"] = keypad
    return call_rubika("sendMessage", payload, allow_retry=False)


# ---------------------------------------------------------
# استخراج تفکیک‌شده: کلیک شیشه‌ای vs پیام متنی
# ---------------------------------------------------------
BUTTON_ACTIONS = {"channels", "about", "private", "rubika", "aparat", "back"}


def parse_payload(data: dict):
    update = data.get("update") if isinstance(data.get("update"), dict) else {}
    inline = (
        data.get("inline_message")
        if isinstance(data.get("inline_message"), dict)
        else (update.get("inline_message") if isinstance(update.get("inline_message"), dict) else {})
    )
    msg = update.get("new_message") if isinstance(update.get("new_message"), dict) else {}

    chat_id = inline.get("chat_id") or update.get("chat_id") or msg.get("chat_id")
    msg_id = inline.get("message_id") or msg.get("message_id") or update.get("message_id")
    text = (inline.get("text") or msg.get("text") or update.get("text") or "").strip()

    button_id = None
    for box in (inline, msg, update, data):
        if not isinstance(box, dict):
            continue
        for k in ("aux_data", "aux"):
            aux = box.get(k)
            if isinstance(aux, dict) and aux.get("button_id"):
                button_id = str(aux["button_id"]).strip()
                break
        if button_id:
            break

    is_button_click = bool(button_id)
    return (
        str(chat_id) if chat_id is not None else None,
        str(msg_id) if msg_id is not None else None,
        text,
        button_id,
        is_button_click,
    )


def route_event(chat_id: str, text: str, button_id: str | None, is_button_click: bool):
    if is_button_click and button_id in BUTTON_ACTIONS:
        action = button_id
    else:
        normalized = text.lower()
        if normalized in ("/start", "start", "شروع"):
            action = "start"
        elif normalized == "/ping":
            action = "ping"
        else:
            action = "unknown"

    if action == "ping":
        call_rubika("sendMessage", {"chat_id": chat_id, "text": "وضعیت سرویس: فعال و در دسترس"})
    elif action == "start":
        send_card(
            chat_id,
            "ربات رسمی Voltrix88",
            [
                "به درگاه رسمی Voltrix88 خوش آمدید.",
                "برای مشاهده بخش‌ها از دکمه‌های زیر استفاده کنید.",
            ],
            keypad_main(),
        )
    elif action == "about":
        send_card(
            chat_id,
            "درباره Voltrix88",
            [
                "Voltrix88 تولیدکننده محتوای سرگرم‌کننده، استریمر و آپاراتر است.",
                "زمان انتشار ویدیوها: جمعه‌های تابستان، ساعت ۲۲:۰۰",
                "زمان پخش استریم‌ها: متغیر و اعلام‌شده در کانال‌ها",
            ],
            keypad_back(),
            "سپاس از همراهی شما.",
        )
    elif action == "channels":
        send_card(
            chat_id,
            "کانال‌های رسمی Voltrix88",
            [
                "ارتباط مستقیم: @voltrix88",
                "کانال روبیکا: @voltrix88official",
                "کانال آپارات: aparat.com/voltrix88",
            ],
            keypad_channels(),
        )
    elif action == "private":
        send_card(chat_id, "ارتباط مستقیم", ["https://rubika.ir/voltrix88"], keypad_channels())
    elif action == "rubika":
        send_card(chat_id, "کانال رسمی روبیکا", ["https://rubika.ir/voltrix88official"], keypad_channels())
    elif action == "aparat":
        send_card(chat_id, "کانال رسمی آپارات", ["https://aparat.com/voltrix88"], keypad_channels())
    elif action == "back":
        send_card(chat_id, "منوی اصلی", ["لطفاً بخش موردنظر خود را انتخاب کنید."], keypad_main())
    else:
        send_card(
            chat_id,
            "منوی اصلی",
            ["برای دسترسی به بخش‌ها از دکمه‌های زیر یا دستور /start استفاده کنید."],
            keypad_main(),
        )


def process_update(data: dict):
    update = data.get("update") if isinstance(data.get("update"), dict) else {}
    has_inline = isinstance(data.get("inline_message"), dict) or isinstance(update.get("inline_message"), dict)
    if update.get("type") == "RemovedMessage" and not has_inline:
        return

    chat_id, msg_id, text, button_id, is_button_click = parse_payload(data)
    if not chat_id:
        return
    if not is_button_click and seen_before(msg_id):
        return

    print(f"Event | click={is_button_click} | btn={button_id!r} | text={text!r}")
    route_event(chat_id, text, button_id, is_button_click)


# ---------------------------------------------------------
# ثبت اختیاری وب‌هوک در پس‌زمینه
# ---------------------------------------------------------
def register_webhook_bg():
    global _WEBHOOK_DONE
    if not TOKEN or os.environ.get("RUN_WEBHOOK_REGISTER") != "1":
        return
    with _WEBHOOK_LOCK:
        if _WEBHOOK_DONE:
            return
        res = call_rubika(
            "updateBotEndpoints",
            {"url": WEBHOOK_URL, "type": "ReceiveUpdate"},
            allow_retry=True,
        )
        status_ok = isinstance(res, dict) and res.get("status") == "OK"
        done = ((res.get("data") or {}).get("status") == "Done") if isinstance(res, dict) else False
        if status_ok and done:
            _WEBHOOK_DONE = True
            print("Webhook registered.")


threading.Thread(target=register_webhook_bg, daemon=True).start()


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
    EXECUTOR.submit(process_update, data)
    return jsonify({"ok": True})


if __name__ == "__main__":
    register_webhook_bg()
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 10000)))
