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

KEYPADS = {
    "main": {
        "rows": [
            {
                "buttons": [
                    {"id": "channels", "type": "Simple", "button_text": "کانال‌های رسمی"},
                    {"id": "about", "type": "Simple", "button_text": "درباره Voltrix88"},
                ]
            }
        ]
    },
    "channels": {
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
    },
    "back": {
        "rows": [
            {
                "buttons": [
                    {"id": "back", "type": "Simple", "button_text": "بازگشت به منوی اصلی"}
                ]
            }
        ]
    },
}

VIEWS = {
    "start": (
        "ربات رسمی Voltrix88\n"
        "────────────────────\n"
        "به درگاه رسمی Voltrix88 خوش آمدید.\n"
        "برای دسترسی به بخش‌ها از دکمه‌های زیر استفاده کنید.",
        "main",
    ),
    "about": (
        "درباره Voltrix88\n"
        "────────────────────\n"
        "Voltrix88 تولیدکننده محتوای سرگرم‌کننده، استریمر و آپاراتر است.\n"
        "زمان انتشار ویدیوها: جمعه‌های تابستان، ساعت ۲۲:۰۰\n"
        "زمان پخش استریم‌ها: متغیر و اعلام‌شده در کانال‌ها\n"
        "────────────────────\n"
        "سپاس از همراهی شما.",
        "back",
    ),
    "channels": (
        "کانال‌های رسمی Voltrix88\n"
        "────────────────────\n"
        "ارتباط مستقیم: @voltrix88\n"
        "کانال روبیکا: @voltrix88official\n"
        "کانال آپارات: aparat.com/voltrix88",
        "channels",
    ),
    "private": (
        "ارتباط مستقیم\n"
        "────────────────────\n"
        "https://rubika.ir/voltrix88",
        "channels",
    ),
    "rubika": (
        "کانال رسمی روبیکا\n"
        "────────────────────\n"
        "https://rubika.ir/voltrix88official",
        "channels",
    ),
    "aparat": (
        "کانال رسمی آپارات\n"
        "────────────────────\n"
        "https://aparat.com/voltrix88",
        "channels",
    ),
    "back": (
        "منوی اصلی\n"
        "────────────────────\n"
        "لطفاً بخش موردنظر خود را انتخاب کنید.",
        "main",
    ),
}

BUTTON_IDS = set(VIEWS.keys()) - {"start"}
BUTTON_KEY_NAMES = ("button_id", "callback_data", "callback_id", "action_id")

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
            print(f"[API {method}] status={data.get('status')}", flush=True)
            return data
        except Exception as exc:
            print(f"[API {method}] attempt={attempt}/{retries} err={exc}", flush=True)
            if attempt < retries:
                time.sleep(1.2 * attempt)
    return None


def send_view(chat_id: str, view_name: str):
    text, keypad_name = VIEWS[view_name]
    payload = {
        "chat_id": chat_id,
        "text": text,
        "inline_keypad": KEYPADS[keypad_name],
    }
    api_post("sendMessage", payload, retries=1)


def is_duplicate_text(msg_id: str | None) -> bool:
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


def walk_find_button_id(node) -> str | None:
    if isinstance(node, dict):
        for key in BUTTON_KEY_NAMES:
            val = node.get(key)
            if isinstance(val, (str, int)) and str(val).strip():
                return str(val).strip()
        for aux_key in ("aux_data", "aux"):
            aux = node.get(aux_key)
            if isinstance(aux, dict):
                found_aux = walk_find_button_id(aux)
                if found_aux:
                    return found_aux
        for val in node.values():
            found = walk_find_button_id(val)
            if found:
                return found
    elif isinstance(node, list):
        for item in node:
            found = walk_find_button_id(item)
            if found:
                return found
    return None


def extract_incoming(raw: dict) -> tuple[str | None, str | None, str | None, str]:
    update = raw.get("update") if isinstance(raw.get("update"), dict) else {}
    inline = raw.get("inline_message") if isinstance(raw.get("inline_message"), dict) else {}
    if not inline and isinstance(update.get("inline_message"), dict):
        inline = update["inline_message"]

    msg = update.get("new_message") if isinstance(update.get("new_message"), dict) else {}
    primary = inline or msg or update

    chat_id = (
        primary.get("chat_id")
        or update.get("chat_id")
        or msg.get("chat_id")
        or raw.get("chat_id")
    )
    msg_id = (
        primary.get("message_id")
        or msg.get("message_id")
        or update.get("message_id")
    )
    text = (
        primary.get("text")
        or msg.get("text")
        or update.get("text")
        or ""
    ).strip()

    button_id = (
        walk_find_button_id(inline)
        or walk_find_button_id(msg)
        or walk_find_button_id(update)
        or walk_find_button_id(raw)
    )

    return (
        str(chat_id) if chat_id is not None else None,
        str(msg_id) if msg_id is not None else None,
        button_id,
        text,
    )


def handle_incoming(raw: dict):
    update = raw.get("update") if isinstance(raw.get("update"), dict) else {}
    if update.get("type") == "RemovedMessage" and "inline_message" not in raw:
        return

    chat_id, msg_id, button_id, text = extract_incoming(raw)
    if not chat_id:
        print("[RAW NO CHAT]", json.dumps(raw, ensure_ascii=False)[:400], flush=True)
        return

    if button_id is None and is_duplicate_text(msg_id):
        return

    print(f"[IN] chat={chat_id} btn={button_id!r} text={text!r}", flush=True)

    if button_id in BUTTON_IDS:
        send_view(chat_id, button_id)
        return

    cmd = text.lower()
    if cmd in ("/start", "start", "شروع"):
        send_view(chat_id, "start")
    elif cmd == "/ping":
        api_post("sendMessage", {"chat_id": chat_id, "text": "وضعیت سرویس: فعال و در دسترس"})
    elif cmd == "/about":
        send_view(chat_id, "about")
    elif cmd == "/channels":
        send_view(chat_id, "channels")
    else:
        send_view(chat_id, "start")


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
