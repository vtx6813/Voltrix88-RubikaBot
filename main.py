from flask import Flask, request, jsonify
import requests
import os

app = Flask(name)

TOKEN = os.environ.get("RUBIKA_TOKEN")

API = f"https://botapi.rubika.ir/v3/{TOKEN}/"

@app.route("/", methods=["GET"])
def home():
return "Voltrix88 Rubika Bot is running!"

@app.route("/webhook", methods=["POST"])
def webhook():
data = request.get_json(silent=True) or {}

print("Update received:", data)

return jsonify({"ok": True})

if name == "main":
app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 10000)))
