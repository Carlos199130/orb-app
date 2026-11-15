"""Avisos: consola siempre; Telegram, Discord o webhook si están configurados en .env."""
from __future__ import annotations

import logging
import os

import requests

log = logging.getLogger("orb")


def channels() -> list[str]:
    out = ["consola"]
    if os.getenv("TELEGRAM_BOT_TOKEN") and os.getenv("TELEGRAM_CHAT_ID"):
        out.append("telegram")
    if os.getenv("DISCORD_WEBHOOK_URL"):
        out.append("discord")
    if os.getenv("ALERT_WEBHOOK_URL"):
        out.append("webhook")
    return out


def notify(text: str, payload: dict | None = None) -> None:
    print("\n" + "─" * 60 + "\n" + text + "\n" + "─" * 60, flush=True)
    tok, chat = os.getenv("TELEGRAM_BOT_TOKEN"), os.getenv("TELEGRAM_CHAT_ID")
    if tok and chat:
        _post(f"https://api.telegram.org/bot{tok}/sendMessage", {"chat_id": chat, "text": text})
    if os.getenv("DISCORD_WEBHOOK_URL"):
        _post(os.environ["DISCORD_WEBHOOK_URL"], {"content": text[:1990]})
    if os.getenv("ALERT_WEBHOOK_URL"):
        _post(os.environ["ALERT_WEBHOOK_URL"], {"text": text, **(payload or {})})


def _post(url: str, body: dict) -> None:
    try:
        r = requests.post(url, json=body, timeout=10)
        if r.status_code >= 300:
            log.warning("Aviso no enviado (%s): %s", r.status_code, r.text[:200])
    except Exception as e:  # un fallo de avisos no debe parar el motor
        log.warning("Aviso no enviado: %s", e)
