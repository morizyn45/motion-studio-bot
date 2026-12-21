"""Telegram command / callback parsing (pure functions, unit-tested)."""
from __future__ import annotations

import re

from .storyboard import normalize_aspect, normalize_theme

TEMPLATE_COMMANDS = {"story": "story", "quote": "quote", "chart": "chart", "hook": "hook", "bumper": "hook"}

HELP_TEXT = """🎬 Motion Studio — turn text into motion-graphics videos.

Just paste any story, X post, quote or idea and I'll make a video.

Templates:
• /story <text> — Viral Story Breakdown (3s hook + story beats + takeaway)
• /quote <speaker> | <quote> — Editorial Quote Card
• /chart <title> | <label:value, label:value> — Animated Finance Chart
• /hook <headline> | <subtext> — 3-Second Hook Bumper

Look:
• /style — pick Obsidian Gold, Terminal Green or Clean Editorial
• /format — 16:9 for X or 9:16 for Shorts/TikTok
• /sound — turn the sound effects on or off
• /settings — show your current choices

Example:
/chart Bitcoin vs Gold | Bitcoin: 120%, Gold: 27%, S&P 500: 23%

After every video you get buttons to switch format, style, template or sound and re-render."""


def parse_command(text: str) -> dict:
    """Return {"kind": ..., ...}. kinds: start, help, story/quote/chart/hook, style, format, sound, settings,
    claim, text, empty, unknown."""
    text = (text or "").strip()
    if not text:
        return {"kind": "empty"}
    if not text.startswith("/"):
        return {"kind": "text", "text": text}
    m = re.match(r"^/([A-Za-z_]+)(?:@\w+)?\s*(.*)$", text, re.S)
    if not m:
        return {"kind": "unknown", "command": text}
    cmd, arg = m.group(1).lower(), m.group(2).strip()
    if cmd == "start":
        return {"kind": "claim", "code": arg} if arg else {"kind": "start"}
    if cmd == "claim":
        return {"kind": "claim", "code": arg}
    if cmd == "help":
        return {"kind": "help"}
    if cmd in TEMPLATE_COMMANDS:
        return {"kind": TEMPLATE_COMMANDS[cmd], "text": arg}
    if cmd in ("style", "theme"):
        return {"kind": "style", "value": normalize_theme(arg) if arg else None, "raw": arg}
    if cmd in ("format", "aspect"):
        return {"kind": "format", "value": normalize_aspect(arg) if arg else None, "raw": arg}
    if cmd in ("sound", "mute", "audio"):
        v = arg.lower()
        if cmd == "mute":
            val = False if v in ("", "on", "yes") else True
        else:
            val = {"on": True, "off": False, "mute": False, "unmute": True}.get(v)
        return {"kind": "sound", "value": val}
    if cmd == "settings":
        return {"kind": "settings"}
    return {"kind": "unknown", "command": cmd}


def parse_callback(data: str):
    """Callback data: 'r|<job>|<field>|<value>' or 'm|<field>' for menus."""
    parts = (data or "").split("|")
    if len(parts) == 4 and parts[0] == "r":
        return {"job": parts[1], "field": parts[2], "value": parts[3]}
    if len(parts) == 2 and parts[0] == "m":
        return {"menu": parts[1]}
    return None


THEME_LABELS = {"obsidian": "🟡 Obsidian Gold", "terminal": "🟢 Terminal Green", "editorial": "⚪ Clean Editorial"}
ASPECT_LABELS = {"16:9": "🖥 16:9 X", "9:16": "📱 9:16 Shorts"}
TEMPLATE_LABELS = {"story": "📖 Story", "quote": "❝ Quote", "chart": "📊 Chart", "hook": "⚡ Hook"}


def result_keyboard(job: str, cur: dict) -> dict:
    def b(label, field, value, active):
        return {"text": ("✅ " if active else "") + label, "callback_data": "r|%s|%s|%s" % (job, field, value)}
    return {"inline_keyboard": [
        [b(ASPECT_LABELS["16:9"], "aspect", "16x9", cur["aspect"] == "16:9"),
         b(ASPECT_LABELS["9:16"], "aspect", "9x16", cur["aspect"] == "9:16")],
        [b(THEME_LABELS[t], "theme", t, cur["theme"] == t) for t in ("obsidian", "terminal", "editorial")],
        [b(TEMPLATE_LABELS[t], "template", t, cur["template"] == t) for t in ("story", "quote", "chart", "hook")],
        [b("🔊 Sound on", "audio", "on", cur["audio"]), b("🔇 Muted", "audio", "off", not cur["audio"])],
    ]}


def choice_keyboard(menu: str) -> dict:
    if menu == "style":
        row = [{"text": THEME_LABELS[t], "callback_data": "m|theme:" + t} for t in THEME_LABELS]
        return {"inline_keyboard": [row]}
    row = [{"text": ASPECT_LABELS[a], "callback_data": "m|aspect:" + a.replace(":", "x")} for a in ASPECT_LABELS]
    return {"inline_keyboard": [row]}
