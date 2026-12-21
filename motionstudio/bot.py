"""Motion Studio Telegram bot on GitHub Actions.

  python -m motionstudio.bot poll   -> long-poll Telegram for ~5.5 h, render videos, then hand over to the next run
  python -m motionstudio.bot fail   -> tell the owner the run crashed

Owner lock: ALLOWED_CHAT_IDS (comma separated user/chat ids) and/or CLAIM_CODE. If neither is set, the first chat to
send /start becomes the owner (stored in the persistent state). Everyone else is refused, so strangers cannot burn
GitHub Actions minutes.
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
import traceback
import uuid
from pathlib import Path

from . import store as S
from . import tg
from .commands import (ASPECT_LABELS, HELP_TEXT, TEMPLATE_LABELS, THEME_LABELS, choice_keyboard, parse_callback,
                       parse_command, result_keyboard)
from .storyboard import normalize_aspect, normalize_theme, plan_storyboard

PRIVATE_MSG = "Motion Studio is private. If you are the owner, send /claim followed by your claim code."
MAX_JOBS = 30


def _allowed_ids() -> set:
    raw = os.environ.get("ALLOWED_CHAT_IDS", "") + "," + os.environ.get("ALLOWED_USER_ID", "")
    return {x.strip() for x in raw.split(",") if x.strip()}


def is_authorized(st: dict, uid: str, chat: str) -> bool:
    allowed = _allowed_ids()
    if allowed:
        return uid in allowed or chat in allowed
    return bool(st.get("owner_id")) and uid == str(st["owner_id"])


def try_claim(st: dict, uid: str, code: str) -> bool:
    """Claim ownership with CLAIM_CODE, or (only if no lock is configured and nobody owns it yet) by being first."""
    if _allowed_ids():
        return uid in _allowed_ids()
    want = os.environ.get("CLAIM_CODE", "").strip()
    if want:
        return bool(code) and code.strip() == want
    if not st.get("owner_id"):
        st["owner_id"] = uid
        return True
    return uid == str(st["owner_id"])


def chat_settings(st: dict, chat) -> dict:
    c = st["chats"].setdefault(str(chat), {})
    c.setdefault("aspect", "16:9")
    c.setdefault("theme", None)  # None = auto per template
    c.setdefault("audio", True)
    return c


def settings_text(c: dict) -> str:
    return ("Your settings:\n• Format: %s\n• Style: %s\n• Sound: %s" % (
        ASPECT_LABELS[c["aspect"]], THEME_LABELS.get(c["theme"], "✨ Auto"), "on 🔊" if c["audio"] else "off 🔇"))


def render_job(job: dict, out_dir: Path) -> tuple:
    from .render import render_video
    sb = plan_storyboard(job["text"], job["template"], job["aspect"], job["theme"], use_llm=True)
    sb["aspect"] = job["aspect"]
    if job.get("theme"):
        sb["theme"] = job["theme"]
    out = out_dir / ("motion_%s_%s.mp4" % (sb["template"], job["aspect"].replace(":", "x")))
    info = render_video(sb, out, audio=job["audio"])
    return sb, info


def _caption(sb: dict) -> str:
    return "%s · %s · %s · %.0fs\n%s" % (TEMPLATE_LABELS[sb["template"]], ASPECT_LABELS[sb["aspect"]],
                                        THEME_LABELS[sb["theme"]], sb["duration"], sb["title"][:150])


def deliver(chat, job_id: str, job: dict) -> None:
    tg.send_message(chat, "🎬 Rendering your %s video (%s)… usually under a minute." % (
        TEMPLATE_LABELS[job["template"]].split(" ", 1)[1], job["aspect"]))
    try:
        with tempfile.TemporaryDirectory(prefix="ms_out_") as td:
            sb, info = render_job(job, Path(td))
            job["theme_used"] = sb["theme"]
            kb = result_keyboard(job_id, {"aspect": job["aspect"], "theme": sb["theme"], "template": sb["template"],
                                          "audio": job["audio"]})
            res = tg.send_video(chat, info["path"], caption=_caption(sb), reply_markup=kb, width=info["width"],
                                height=info["height"], duration=int(round(info["duration"])))
            if not res.get("ok"):
                res = tg.send_document(chat, info["path"], caption=_caption(sb), reply_markup=kb)
            if not res.get("ok"):
                tg.send_message(chat, "Sorry, I couldn't upload the video: %s" % str(res.get("description"))[:200])
            print("rendered %s in %.1fs" % (sb["template"], info["elapsed_s"]), flush=True)
    except Exception as e:
        traceback.print_exc()
        tg.send_message(chat, "Sorry, rendering failed (%s). Try a shorter text or a different template." % type(e).__name__)


def _new_job(st, chat, text, template, c) -> tuple:
    jid = uuid.uuid4().hex[:8]
    job = {"chat": str(chat), "text": text[:6000], "template": template, "aspect": c["aspect"], "theme": c["theme"],
           "audio": c["audio"], "t": time.time()}
    st["jobs"][jid] = job
    if len(st["jobs"]) > MAX_JOBS:
        for k, _ in sorted(st["jobs"].items(), key=lambda kv: kv[1].get("t", 0))[: len(st["jobs"]) - MAX_JOBS]:
            st["jobs"].pop(k, None)
    return jid, job


USAGE = {
    "story": "Send the story after the command, e.g.\n/story In 2008 a janitor quietly invested his paychecks. When he died, he left $8 million.",
    "quote": "Use: /quote <speaker> | <quote>\ne.g. /quote Warren Buffett | Rule No. 1: Never lose money.",
    "chart": "Use: /chart <title> | <label:value, label:value>\ne.g. /chart Returns in 2024 | Bitcoin: 120%, Gold: 27%, S&P 500: 23%",
    "hook": "Use: /hook <headline> | <subtext>\ne.g. /hook He lost $40 million in one day | And came back richer than ever",
}


def handle_message(st: dict, m: dict) -> None:
    chat = (m.get("chat") or {}).get("id")
    uid = str((m.get("from") or {}).get("id", ""))
    text = (m.get("text") or m.get("caption") or "").strip()
    cmd = parse_command(text)
    if not is_authorized(st, uid, str(chat)):
        if cmd["kind"] == "claim" or (cmd["kind"] == "start" and not os.environ.get("CLAIM_CODE", "").strip()
                                      and not _allowed_ids() and not st.get("owner_id")):
            if try_claim(st, uid, cmd.get("code", "")):
                st["owner_id"] = st.get("owner_id") or uid
                tg.send_message(chat, "✅ You are now the owner of Motion Studio.\n\n" + HELP_TEXT)
            else:
                tg.send_message(chat, PRIVATE_MSG)
        elif cmd["kind"] == "start" and not st.get("owner_id") and os.environ.get("CLAIM_CODE", "").strip():
            tg.send_message(chat, "Welcome! Send /claim followed by your claim code to activate your private bot.")
        else:
            tg.send_message(chat, PRIVATE_MSG)
        return
    c = chat_settings(st, chat)
    k = cmd["kind"]
    if k in ("start", "help", "claim"):
        tg.send_message(chat, HELP_TEXT)
    elif k == "settings":
        tg.send_message(chat, settings_text(c))
    elif k == "style":
        if cmd["value"]:
            c["theme"] = cmd["value"]
            tg.send_message(chat, "Style set to %s." % THEME_LABELS[c["theme"]])
        elif cmd["raw"].lower() == "auto":
            c["theme"] = None
            tg.send_message(chat, "Style set to Auto.")
        else:
            tg.send_message(chat, "Pick a style:", reply_markup=choice_keyboard("style"))
    elif k == "format":
        if cmd["value"]:
            c["aspect"] = cmd["value"]
            tg.send_message(chat, "Format set to %s." % ASPECT_LABELS[c["aspect"]])
        else:
            tg.send_message(chat, "Pick a format:", reply_markup=choice_keyboard("format"))
    elif k == "sound":
        c["audio"] = (not c["audio"]) if cmd["value"] is None else bool(cmd["value"])
        tg.send_message(chat, "Sound is now %s." % ("on 🔊" if c["audio"] else "off 🔇"))
    elif k in ("story", "quote", "chart", "hook"):
        if not cmd["text"]:
            tg.send_message(chat, USAGE[k])
            return
        jid, job = _new_job(st, chat, cmd["text"], k, c)
        S.save(st)
        deliver(chat, jid, job)
    elif k == "text":
        from .storyboard import detect_template
        jid, job = _new_job(st, chat, cmd["text"], detect_template(cmd["text"]), c)
        S.save(st)
        deliver(chat, jid, job)
    elif k == "unknown":
        tg.send_message(chat, "I don't know that command.\n\n" + HELP_TEXT)
    else:
        tg.send_message(chat, "Send me text, a story or a quote and I'll turn it into a motion video. /help for examples.")


def handle_callback(st: dict, cb: dict) -> None:
    uid = str((cb.get("from") or {}).get("id", ""))
    msg = cb.get("message") or {}
    chat = (msg.get("chat") or {}).get("id")
    if not is_authorized(st, uid, str(chat)):
        tg.answer_callback_query(cb.get("id"), "This bot is private.")
        return
    data = parse_callback(cb.get("data", ""))
    c = chat_settings(st, chat)
    if not data:
        tg.answer_callback_query(cb.get("id"))
        return
    if "menu" in data:
        field, _, value = data["menu"].partition(":")
        if field == "theme" and normalize_theme(value):
            c["theme"] = normalize_theme(value)
            tg.answer_callback_query(cb.get("id"), "Style: " + THEME_LABELS[c["theme"]])
            tg.send_message(chat, "Style set to %s. Send your text to render." % THEME_LABELS[c["theme"]])
        elif field == "aspect" and normalize_aspect(value):
            c["aspect"] = normalize_aspect(value)
            tg.answer_callback_query(cb.get("id"), "Format: " + c["aspect"])
            tg.send_message(chat, "Format set to %s. Send your text to render." % ASPECT_LABELS[c["aspect"]])
        else:
            tg.answer_callback_query(cb.get("id"))
        return
    job = st["jobs"].get(data["job"])
    if not job:
        tg.answer_callback_query(cb.get("id"), "This video expired. Please send the text again.")
        return
    field, value = data["field"], data["value"]
    new = dict(job)
    if field == "aspect" and normalize_aspect(value):
        new["aspect"] = normalize_aspect(value)
    elif field == "theme" and normalize_theme(value):
        new["theme"] = normalize_theme(value)
    elif field == "template" and value in ("story", "quote", "chart", "hook"):
        new["template"] = value
    elif field == "audio":
        new["audio"] = value == "on"
    else:
        tg.answer_callback_query(cb.get("id"))
        return
    if all(new[x] == job.get(x) for x in ("aspect", "theme", "template", "audio")) and not (
            field == "theme" and job.get("theme") is None):
        tg.answer_callback_query(cb.get("id"), "Already using this option.")
        return
    tg.answer_callback_query(cb.get("id"), "Re-rendering…")
    jid, job2 = _new_job(st, chat, new["text"], new["template"], c)
    job2.update({k: new[k] for k in ("aspect", "theme", "audio")})
    S.save(st)
    deliver(chat, jid, job2)


def handle_update(st: dict, u: dict) -> None:
    try:
        if u.get("callback_query"):
            handle_callback(st, u["callback_query"])
        else:
            m = u.get("message") or u.get("edited_message")
            if m and (m.get("chat") or {}).get("id"):
                handle_message(st, m)
    except Exception:
        traceback.print_exc()


def poll() -> None:
    minutes = float(os.environ.get("POLL_MINUTES", "330"))
    t0 = time.time()
    st = S.load()
    offset = st.get("tg_offset")
    me = tg.call("getMe")
    print("Motion Studio poller started as @%s" % ((me.get("result") or {}).get("username", "?")), flush=True)
    try:
        while (time.time() - t0) / 60 < minutes:
            res = tg.get_updates(offset, timeout=50)
            if not res.get("ok"):
                print("getUpdates:", str(res.get("description"))[:200], flush=True)
                if res.get("error_code") == 409:
                    time.sleep(20)
                else:
                    time.sleep(5)
                continue
            for u in res.get("result") or []:
                offset = u["update_id"] + 1
                handle_update(st, u)
                st["tg_offset"] = offset
                S.save(st)
    finally:
        st["tg_offset"] = offset
        S.save(st)
        print("poller done after %.1f min" % ((time.time() - t0) / 60), flush=True)


def fail() -> None:
    st = S.load()
    targets = _allowed_ids() or ({str(st["owner_id"])} if st.get("owner_id") else set())
    for chat in targets:
        tg.send_message(int(chat), "Motion Studio crashed or was stopped on GitHub Actions. If something you sent got no reply, please send it again.")


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    if mode == "poll":
        poll()
    elif mode == "fail":
        fail()
    else:
        print("usage: python -m motionstudio.bot poll|fail")
        sys.exit(2)
