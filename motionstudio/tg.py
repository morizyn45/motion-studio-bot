"""Minimal Telegram Bot API client (stdlib only). Never logs the token."""
from __future__ import annotations

import json
import mimetypes
import os
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path


def _token() -> str:
    t = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if not t:
        raise RuntimeError("TELEGRAM_BOT_TOKEN is not set")
    return t


def _scrub(msg: str) -> str:
    t = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    return msg.replace(t, "***") if t else msg


def call(method: str, params: dict | None = None, files: dict | None = None, timeout: float = 60):
    url = "https://api.telegram.org/bot" + _token() + "/" + method
    params = {k: v for k, v in (params or {}).items() if v is not None}
    if files:
        boundary = uuid.uuid4().hex
        body = bytearray()
        for k, v in params.items():
            if isinstance(v, (dict, list)):
                v = json.dumps(v)
            body += ("--%s\r\nContent-Disposition: form-data; name=\"%s\"\r\n\r\n%s\r\n" % (boundary, k, v)).encode()
        for k, path in files.items():
            path = Path(path)
            ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
            body += ("--%s\r\nContent-Disposition: form-data; name=\"%s\"; filename=\"%s\"\r\nContent-Type: %s\r\n\r\n"
                     % (boundary, k, path.name, ctype)).encode()
            body += path.read_bytes() + b"\r\n"
        body += ("--%s--\r\n" % boundary).encode()
        req = urllib.request.Request(url, data=bytes(body), headers={"Content-Type": "multipart/form-data; boundary=" + boundary})
    else:
        req = urllib.request.Request(url, data=json.dumps(params).encode(), headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        try:
            return json.loads(e.read().decode())
        except Exception:
            return {"ok": False, "description": "HTTP %s" % e.code}
    except Exception as e:
        return {"ok": False, "description": _scrub("%s: %s" % (type(e).__name__, e))}


def get_updates(offset=None, timeout=50):
    return call("getUpdates", {"offset": offset, "timeout": timeout, "allowed_updates": ["message", "callback_query"]},
                timeout=timeout + 15)


def send_message(chat, text, reply_markup=None):
    return call("sendMessage", {"chat_id": chat, "text": text[:4096], "reply_markup": reply_markup,
                                "disable_web_page_preview": True})


def send_video(chat, path, caption=None, reply_markup=None, width=None, height=None, duration=None):
    return call("sendVideo", {"chat_id": chat, "caption": (caption or "")[:1024], "reply_markup": reply_markup,
                              "supports_streaming": "true", "width": width, "height": height, "duration": duration},
                files={"video": path}, timeout=300)


def send_document(chat, path, caption=None, reply_markup=None):
    return call("sendDocument", {"chat_id": chat, "caption": (caption or "")[:1024], "reply_markup": reply_markup},
                files={"document": path}, timeout=300)


def answer_callback_query(cid, text=None):
    return call("answerCallbackQuery", {"callback_query_id": cid, "text": text})


def edit_reply_markup(chat, message_id, reply_markup):
    return call("editMessageReplyMarkup", {"chat_id": chat, "message_id": message_id, "reply_markup": reply_markup})
