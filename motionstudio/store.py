"""Persistent bot state (owner id, Telegram offset, per-chat settings, recent jobs).

Stored as JSON on the repo's data branch. When STORE_KEY is set the file is Fernet-encrypted, so a public repo
never exposes chat ids in clear."""
from __future__ import annotations

import json
import os
from pathlib import Path

EMPTY = {"owner_id": None, "tg_offset": None, "chats": {}, "jobs": {}}


def _dir() -> Path:
    return Path(os.environ.get("STORE_DIR", "store"))


def _fernet():
    key = os.environ.get("STORE_KEY", "").strip()
    if not key:
        return None
    from cryptography.fernet import Fernet
    return Fernet(key.encode())


def load() -> dict:
    d = _dir()
    enc, plain = d / "state.json.enc", d / "state.json"
    data = None
    try:
        if enc.exists():
            f = _fernet()
            data = json.loads(f.decrypt(enc.read_bytes()) if f else enc.read_bytes())
        elif plain.exists():
            data = json.loads(plain.read_text())
    except Exception as e:
        print("store load failed:", type(e).__name__, flush=True)
    if not isinstance(data, dict):
        data = {}
    for k, v in EMPTY.items():
        data.setdefault(k, json.loads(json.dumps(v)))
    return data


def save(data: dict) -> None:
    d = _dir()
    d.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(data, ensure_ascii=False).encode()
    f = _fernet()
    if f:
        (d / "state.json.enc").write_bytes(f.encrypt(raw))
        if (d / "state.json").exists():
            (d / "state.json").unlink()
    else:
        (d / "state.json").write_bytes(raw)
