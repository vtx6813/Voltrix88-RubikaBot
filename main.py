import json
import os
import queue
import threading
import time
from flask import Flask, jsonify, request
import requests

app = Flask(__name__)

BOT_TOKEN = os.environ.get("RUBIKA_TOKEN", "").strip()
WEBHOOK_URL = "https://voltrix88-rubikabot-1.onrender.com/webhook"
BASE_URL = f"https://botapi.rubika.ir/v3/{BOT_TOKEN}" if BOT_TOKEN else ""

# ---------------------------------------------------------------------------
# کیبورد ثابت پایین صفحه (همیشه ۳ دکمه - بدون inline_keypad)
# ---------------------------------------------------------------------------
FIXED_CHAT_KEYPAD = {
    "rows": [
        {
            "buttons": [
                {"id": "menu", "type": "Simple", "button_text": "منو"},
                {"id": "about", "type": "Simple", "button_text": "توضیحات"},
                {"id": "channels", "type": "Simple", "button_text": "کانال ها"},
            ]
        }
    ]
}

# ---------------------------------------------------------------------------
# متن پیام‌ها و لینک‌های مستقیم
# ---------------------------------------------------------------------------
TEXT_VIEWS = {
    "menu": (
        "ربات رسمی Voltrix88\n"
        "────────────────────\n"
        "به درگاه رسمی Voltrix88 خوش آمدید.\n\n"
        "• ارتباط مستقیم: https://rubika.ir/voltrix88\n"
        "• کانال روبیکا: https://rubika.ir/voltrix88official\n"
        "• کانال آپارات: https://aparat.com/voltrix88\n\n"
        "دستورها: /start | /about | /channels | /ping"
    ),
    "about": (
        "توضیحات و درباره Voltrix88\n"
        "────────────────────\n"
        "Voltrix88 تولیدکننده محتوای سرگرم‌کننده، استریمر و آپاراتر است.\n"
        "• زمان انتشار ویدیوها: جمعه‌های تابستان، ساعت ۲۲:۰۰\n"
        "• زمان پخش استریم‌ها: متغیر و اعلام‌شده در کانال‌ها\n"
        "────────────────────\n"
        "سپاس از همراهی شما."
    ),
    "channels": (
        "کانال‌های رسمی Voltrix88\n"
        "────────────────────\n"
        "• ارتباط مستقیم: https://rubika.ir/voltrix88\n"
        "• کانال روبیکا: https://rubika.ir/voltrix88official\n"
        "• کانال آپارات: https://aparat.com/voltrix88"
    ),
    "ping": "وضعیت سرویس: فعال و در دسترس",
}

ACTION_MAP = {
    "menu": "menu",
    "منو": "menu",
    "/start": "menu",
    "start": "menu",
    "شروع": "menu",
    "about": "about",
    "توضیحات": "about",
    "ℹ️ توضیحات": "about",
    "✦ توضیحات": "about",
    "/about": "about",
    "channels": "channels",
    "کانال ها": "channels",
    "کانال‌ها": "channels",
    "کانال های رسمی": "channels",
    "/channels": "channels",
    "/ping": "ping",
}

# ---------------------------------------------------------------------------
# کلاینت API و صف پردازش
# ---------------------------------------------------------------------------
SESSION = requests.Session()
EVENT_QUEUE: queue.Queue[dict] = queue.Queue(maxsize=2000)
RECENT_MSG_IDS: dict[str, float] = {}
RECENT_LOCK = threading.Lock()
_WEBHOOK_LOCK = threading.Lock()
_WEBHOOK_REGISTERED = False


def api_post(method: str, body: dict, retries: int = 1) -> dict | None:
    if not BOT_TOKEN:
        print("[ERR] RUBIKA_TOKEN is not set", flush=True)
        return None

    url = f"{BASE_URL}/{method}"
    for attempt in range(1, retries + 1):
        try:
            resp = SESSION.post(url, json=body, timeout=(8, 25))
            resp.raise_for_status()
            data = resp.json()
            status = data.get("status") if isinstance(data, dict) else None
            if status == "OK":
                print(f"[API {method}] status=OK", flush=True)
            else:
                print(f"[API {method}] raw={json.dumps(data, ensure_ascii=False)}", flush=True)
            return data
        except Exception as exc:
            print(f"[API {method}] attempt={attempt}/{retries} err={exc}", flush=True)
            if attempt < retries:
                time.sleep(1.2 * attempt)
    return None


def is_ok(res: dict | None) -> bool:
    return isinstance(res, dict) and res.get("status") == "OK"


def send_view(chat_id: str, view_key: str):
    text = TEXT_VIEWS[view_key]

    # 1) تلاش با chat_keypad و chat_keypad_type="New"
    res = api_post(
        "sendMessage",
        {
            "chat_id": chat_id,
            "text": text,
            "chat_keypad": FIXED_CHAT_KEYPAD,
            "chat_keypad_type": "New",
        },
        retries=1,
    )
    if is_ok(res):
        return

    # 2) تلاش با chat_keypad بدون chat_keypad_type
    res = api_post(
        "sendMessage",
        {
            "chat_id": chat_id,
            "text": text,
            "chat_keypad": FIXED_CHAT_KEYPAD,
        },
        retries=1,
    )
    if is_ok(res):
        return

    # 3) fallback قطعی: ارسال متن ساده تا /start بی‌جواب نماند
    print("[WARN] Keypad rejected by Rubika; sending plain text fallback", flush=True)
    api_post("sendMessage", {"chat_id": chat_id, "text": text}, retries=1)


def is_duplicate_message(msg_id: str | None) -> bool:
    if not msg_id:
        return False
    now = time.time()
    with RECENT_LOCK:
        stale = [k for k, ts in RECENT_MSG_IDS.items() if now - ts > 180]
        for k in stale:
            del RECENT_MSG_IDS[k]
        if msg_id in RECENT_MSG_IDS:
            return True
        RECENT_MSG_IDS[msg_id] = now
    return False


def find_button_id(node) -> str | None:
    if isinstance(node, dict):
        for key in ("button_id", "callback_data", "callback_id", "action_id"):
            val = node.get(key)
            if isinstance(val, (str, int)) and str(val).strip():
                return str(val).strip()
        for aux_key in ("aux_data", "aux"):
            aux = node.get(aux_key)
            if isinstance(aux, dict):
                found = find_button_id(aux)
                if found:
                    return found
        for val in node.values():
            found = find_button_id(val)
            if found:
                return found
    elif isinstance(node, list):
        for item in node:
            found = find_button_id(item)
            if found:
                return found
    return None


def extract_incoming(raw: dict) -> tuple[str | None, str | None, str | None, str]:
    update = raw.get("update") if isinstance(raw.get("update"), dict) else {}
    msg = update.get("new_message") if isinstance(update.get("new_message"), dict) else {}

    chat_id = update.get("chat_id") or msg.get("chat_id") or raw.get("chat_id")
    msg_id = msg.get("message_id") or update.get("message_id")
    text = (msg.get("text") or update.get("text") or "").strip()
    button_id = find_button_id(msg) or find_button_id(update) or find_button_id(raw)

    return (
        str(chat_id) if chat_id is not None else None,
        str(msg_id) if msg_id is not None else None,
        button_id,
        text,
    )


def handle_incoming(raw: dict):
    update = raw.get("update") if isinstance(raw.get("update"), dict) else {}
    if update.get("type") == "RemovedMessage":
        return

    chat_id, msg_id, button_id, text = extract_incoming(raw)
    if not chat_id:
        return

    if button_id is None and is_duplicate_message(msg_id):
        return

    normalized_btn = (button_id or "").strip().lower()
    normalized_txt = " ".join(text.lower().split())

    view_key = (
        ACTION_MAP.get(button_id or "")
        or ACTION_MAP.get(normalized_btn)
        or ACTION_MAP.get(text)
        or ACTION_MAP.get(normalized_txt)
    )

    print(f"[IN] chat={chat_id} btn={button_id!r} text={text!r} -> {view_key or 'menu'}", flush=True)

    if view_key in TEXT_VIEWS:
        send_view(chat_id, view_key)
    else:
        send_view(chat_id, "menu")


def worker_loop():
    while True:
        raw = EVENT_QUEUE.get()
        try:
            handle_incoming(raw)
        except Exception as exc:
            print("[WORKER ERR]", exc, flush=True)
        finally:
            EVENT_QUEUE.task_done()


threading.Thread(target=worker_loop, daemon=True).start()


def maybe_register_webhook():
    global _WEBHOOK_REGISTERED
    if not BOT_TOKEN or os.environ.get("RUN_WEBHOOK_REGISTER") != "1":
        return
    with _WEBHOOK_LOCK:
        if _WEBHOOK_REGISTERED:
            return
        res = api_post(
            "updateBotEndpoints",
            {"url": WEBHOOK_URL, "type": "ReceiveUpdate"},
            retries=2,
        )
        data_status = (res.get("data") or {}).get("status") if isinstance(res, dict) else None
        if isinstance(res, dict) and res.get("status") == "OK" and data_status == "Done":
            _WEBHOOK_REGISTERED = True
            print("[WEBHOOK] Registered successfully.", flush=True)
        else:
            print("[WEBHOOK] Not confirmed:", res, flush=True)


threading.Thread(target=maybe_register_webhook, daemon=True).start()


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------
@app.route("/", methods=["GET", "HEAD"])
def root():
    if request.method == "HEAD":
        return "", 200
    return "Voltrix88 Rubika Bot is running!"


@app.route("/webhook", methods=["POST", "HEAD"])
def webhook():
    if request.method == "HEAD":
        return "", 200

    body = request.get_json(silent=True)
    if isinstance(body, dict):
        print("[RAW UPDATE]", json.dumps(body, ensure_ascii=False), flush=True)
        try:
            EVENT_QUEUE.put(body, timeout=2.0)
        except queue.Full:
            print("[WARN] Event queue full after 2s wait; dropping update", flush=True)
    return jsonify({"ok": True})


if __name__ == "__main__":
    maybe_register_webhook()
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 10000)))
