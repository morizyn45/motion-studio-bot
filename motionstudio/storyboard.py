"""MotionStoryboard planning: user text -> structured JSON scenes.

Uses Groq's free tier when GROQ_API_KEY is set (rotating across the same models as ClipCut Pro) and always has a
deterministic, non-LLM fallback, so the bot works with $0 and no key at all.
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from typing import Any

TEMPLATES = ("story", "quote", "chart", "hook")
ASPECTS = {"16:9": (1920, 1080), "9:16": (1080, 1920)}
THEMES = ("obsidian", "terminal", "editorial")
THEME_ALIASES = {
    "obsidian": "obsidian", "gold": "obsidian", "obsidian gold": "obsidian", "obsidiangold": "obsidian",
    "wealth": "obsidian", "finance": "obsidian",
    "terminal": "terminal", "green": "terminal", "terminal green": "terminal", "terminalgreen": "terminal",
    "crypto": "terminal", "trading": "terminal",
    "editorial": "editorial", "clean": "editorial", "clean editorial": "editorial", "cleaneditorial": "editorial",
    "minimal": "editorial", "white": "editorial",
}
DEFAULT_GROQ_MODELS = ("openai/gpt-oss-120b", "qwen/qwen3.8-27b", "openai/gpt-oss-20b")
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
FENCE = chr(96) * 3

MAX_BEATS = 6
MAX_BARS = 6


def normalize_theme(name):
    if not name:
        return None
    key = re.sub(r"[^a-z ]", "", str(name).lower()).strip()
    return THEME_ALIASES.get(key) or THEME_ALIASES.get(key.replace(" ", ""))


def normalize_aspect(name):
    if not name:
        return None
    s = str(name).lower().replace(" ", "")
    if s in ("16:9", "16x9", "169", "x", "landscape", "horizontal", "wide"):
        return "16:9"
    if s in ("9:16", "9x16", "916", "shorts", "short", "tiktok", "vertical", "portrait", "reels"):
        return "9:16"
    return None


def _clean(s: Any, limit: int = 400) -> str:
    s = "" if s is None else str(s)
    s = re.sub(r"\s+", " ", s).strip()
    return s[:limit].strip()


def split_sentences(text: str) -> list:
    text = re.sub(r"[ \t]+", " ", text or "").strip()
    if not text:
        return []
    parts = re.split(r"(?<=[.!?])[\"”]?\s+(?=[\"'“(\[]?[A-Z0-9$£€])|\n+", text)
    return [p.strip() for p in parts if p and p.strip()]


def _shorten(s: str, max_words: int) -> str:
    words = s.split()
    if len(words) <= max_words:
        return s
    return " ".join(words[:max_words]).rstrip(",;:") + "…"


_NUM_RE = re.compile(
    r"(?P<prefix>[$£€₦]?)\s?(?P<num>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)\s?"
    r"(?P<suffix>%|percent\b|x\b|k\b|m\b|bn\b|b\b|billion\b|million\b|trillion\b|thousand\b)?",
    re.IGNORECASE,
)
_SUFFIX_MAP = {"k": "K", "thousand": "K", "m": "M", "million": "M", "b": "B", "bn": "B", "billion": "B",
               "trillion": "T", "percent": "%", "x": "x", "%": "%"}


def extract_numbers(text: str) -> list:
    """Find money / percent / multiple figures with a short label taken from the words before them."""
    found = []
    for m in _NUM_RE.finditer(text or ""):
        raw = m.group("num")
        try:
            val = float(raw.replace(",", ""))
        except ValueError:
            continue
        prefix = m.group("prefix") or ""
        suffix = _SUFFIX_MAP.get((m.group("suffix") or "").lower(), "")
        if not prefix and not suffix and "." not in raw and "," not in raw and 1900 <= val <= 2100:
            continue  # a year, not a stat
        before = text[max(0, m.start() - 60):m.start()]
        words = re.findall(r"[A-Za-z][A-Za-z'-]*", before)
        stop = {"a", "an", "the", "of", "to", "at", "in", "on", "for", "and", "was", "is", "were", "by", "with",
                "from", "about", "around", "over", "nearly", "almost", "just", "only", "than", "that", "it", "he",
                "she", "they", "his", "her", "had", "has", "have", "into", "up", "worth", "made", "then"}
        label_words = [w for w in words[-4:] if w.lower() not in stop][-3:]
        label = " ".join(label_words).strip().title() or "Value"
        decimals = len(raw.split(".")[1]) if "." in raw else 0
        found.append({"label": label, "value": val, "prefix": prefix, "suffix": suffix, "decimals": decimals,
                      "display": f"{prefix}{raw}{suffix}"})
    return found


def parse_chart_spec(text: str):
    """Parse 'Title | label:value, label:value' (also newline / semicolon separated)."""
    text = (text or "").strip()
    title, body = "", text
    if "|" in text:
        title, body = text.split("|", 1)
    elif "\n" in text and ":" in text.split("\n", 1)[1]:
        title, body = text.split("\n", 1)
    bars = []
    for chunk in re.split(r"[,;\n]+", body):
        chunk = chunk.strip()
        if not chunk:
            continue
        if ":" in chunk:
            label, val = chunk.rsplit(":", 1)
        elif "=" in chunk:
            label, val = chunk.rsplit("=", 1)
        else:
            m = re.search(r"(.+?)\s+([-+]?[$£€₦]?\s?\d[\d,.]*\s*[a-zA-Z%]*)\s*$", chunk)
            if not m:
                continue
            label, val = m.group(1), m.group(2)
        vm = re.search(r"([-+]?)\s*([$£€₦]?)\s*(\d[\d,]*(?:\.\d+)?)\s*([a-zA-Z%]*)", val)
        if not vm:
            continue
        sign = -1 if vm.group(1) == "-" else 1
        raw = vm.group(3)
        value = sign * float(raw.replace(",", ""))
        suffix = _SUFFIX_MAP.get(vm.group(4).lower(), vm.group(4)[:3])
        decimals = len(raw.split(".")[1]) if "." in raw else 0
        bars.append({"label": _clean(label, 28), "value": value, "prefix": vm.group(2), "suffix": suffix,
                     "decimals": decimals})
    return _clean(title, 80), bars[:MAX_BARS]


def parse_quote_spec(text: str):
    text = (text or "").strip()
    if "|" in text:
        a, b = text.split("|", 1)
        return _clean(a, 60), _clean(b.strip().strip('"“”'), 400)
    m = re.match(r'^\s*["“](.+)["”]\s*[-—–]\s*(.+)$', text, re.S)
    if m:
        return _clean(m.group(2), 60), _clean(m.group(1), 400)
    m = re.match(r"^(.{2,60}?)\s+(?:said|says)\s*[:,]?\s*[\"“]?(.+?)[\"”]?$", text, re.S | re.I)
    if m and len(m.group(1).split()) <= 5:
        return _clean(m.group(1), 60), _clean(m.group(2), 400)
    m = re.match(r"^(.+)\s+[-—–]\s+([A-Z][\w .']{1,40})$", text, re.S)
    if m and len(m.group(1).split()) > 3:
        return _clean(m.group(2), 60), _clean(m.group(1).strip('"“”'), 400)
    return "", _clean(text.strip('"“”'), 400)


def detect_template(text: str) -> str:
    t = (text or "").strip()
    # chart only for an explicit "Title | a:1, b:2" spec or short "label: value" lines,
    # never for prose that merely contains numbers or comma thousands separators.
    if "|" in t or "\n" in t:
        _, bars = parse_chart_spec(t)
        body = t.split("|", 1)[1] if "|" in t else t
        pairs = len(re.findall(r":\s*[-+]?[$£€₦]?\s?\d", body))
        if len(bars) >= 2 and pairs >= 2 and len(t.split()) <= 60:
            return "chart"
    if re.match(r'^\s*["“].+["”]\s*[-—–]', t, re.S):
        return "quote"
    return "story"


def _pick_highlight(text: str) -> str:
    nums = extract_numbers(text)
    if nums:
        return nums[0]["display"]
    words = [w.strip(".,!?;:\"“”()") for w in text.split()]
    caps = [w for w in words[1:] if w[:1].isupper() and len(w) > 3]
    if caps:
        return caps[0]
    generic = {"that", "this", "with", "from", "they", "their", "there", "about", "would", "could", "which", "because"}
    cand = sorted([w for w in words if w.lower() not in generic], key=len, reverse=True)
    return cand[0] if cand else ""


def fallback_storyboard(text: str, template=None, aspect: str = "16:9", theme=None) -> dict:
    text = (text or "").strip()
    template = template if template in TEMPLATES else detect_template(text)
    aspect = normalize_aspect(aspect) or "16:9"
    theme = normalize_theme(theme)
    sb = {"template": template, "aspect": aspect, "theme": theme, "source": "fallback", "title": "", "scenes": []}
    is_crypto = bool(re.search(r"\b(bitcoin|btc|crypto|ethereum|eth|token|solana|blockchain|altcoin|memecoin)\b",
                               text, re.I))

    if template == "story":
        sents = split_sentences(text) or [text or "Your story"]
        hook = _shorten(sents[0].rstrip("."), 26)
        rest = sents[1:]
        punch = ""
        if len(rest) >= 2:
            punch = rest[-1]
            rest = rest[:-1]
        beats = rest[:MAX_BEATS]
        if len(rest) > MAX_BEATS:
            beats = rest[:MAX_BEATS - 1] + [" ".join(rest[MAX_BEATS - 1:])]
        sb["theme"] = theme or ("terminal" if is_crypto else "obsidian")
        sb["title"] = hook
        scenes = [{"type": "hook", "kicker": "THE STORY", "headline": hook, "highlight": _pick_highlight(hook),
                   "duration": 3.2}]
        for b in beats:
            scenes.append({"type": "beat", "text": _shorten(b, 34), "highlight": _pick_highlight(b),
                           "duration": round(min(5.0, max(2.6, 1.4 + 0.28 * len(b.split()))), 2)})
        if punch:
            scenes.append({"type": "punchline", "text": _shorten(punch, 26), "highlight": _pick_highlight(punch),
                           "duration": 3.4})
        sb["scenes"] = scenes

    elif template == "quote":
        speaker, quote = parse_quote_spec(text)
        sb["theme"] = theme or "editorial"
        sb["title"] = (speaker + ": " if speaker else "") + _shorten(quote, 8)
        sb["scenes"] = [{"type": "quote", "speaker": speaker, "quote": _shorten(quote, 60),
                         "highlight": _pick_highlight(quote),
                         "duration": round(min(12.0, max(6.0, 3.5 + 0.22 * len(quote.split()))), 2)}]

    elif template == "chart":
        title, bars = parse_chart_spec(text)
        if not bars:
            for n in extract_numbers(text)[:MAX_BARS]:
                bars.append({k: n[k] for k in ("label", "value", "prefix", "suffix", "decimals")})
            sents = split_sentences(text)
            title = title or _shorten(sents[0] if sents else "The numbers", 10)
        sb["theme"] = theme or ("terminal" if is_crypto else "obsidian")
        sb["title"] = title or "The numbers"
        sb["scenes"] = [{"type": "chart", "title": sb["title"], "bars": bars,
                         "duration": round(4.5 + 0.7 * len(bars), 2)}]

    else:  # hook
        if "|" in text:
            head, sub = text.split("|", 1)
        else:
            sents = split_sentences(text)
            head, sub = (sents[0] if sents else text), (sents[1] if len(sents) > 1 else "")
        head = _shorten(_clean(head).rstrip("."), 14)
        sb["theme"] = theme or "obsidian"
        sb["title"] = head
        sb["scenes"] = [{"type": "bumper", "headline": head, "subtext": _shorten(_clean(sub), 18),
                         "highlight": _pick_highlight(head), "duration": 3.4}]
    return finalize(sb)


def _num(v: Any, default: float = 0.0) -> float:
    try:
        if isinstance(v, str):
            v = re.sub(r"[,$£€₦%\s]", "", v)
        return float(v)
    except Exception:
        return default


def finalize(sb: dict) -> dict:
    """Validate/clamp a storyboard (from the LLM or fallback) into a safe, renderable form."""
    out = {}
    tpl = str(sb.get("template", "story")).lower()
    out["template"] = tpl if tpl in TEMPLATES else "story"
    out["aspect"] = normalize_aspect(sb.get("aspect")) or "16:9"
    default_theme = {"story": "obsidian", "quote": "editorial", "chart": "obsidian", "hook": "obsidian"}[out["template"]]
    out["theme"] = normalize_theme(sb.get("theme")) or default_theme
    out["title"] = _clean(sb.get("title"), 90)
    out["source"] = sb.get("source", "fallback")
    scenes = []
    for sc in sb.get("scenes") or []:
        if not isinstance(sc, dict):
            continue
        typ = str(sc.get("type", "")).lower()
        d = _num(sc.get("duration"), 3.0)
        if typ == "hook":
            h = _clean(sc.get("headline"), 140)
            if h:
                scenes.append({"type": "hook", "kicker": _clean(sc.get("kicker") or "THE STORY", 24).upper(),
                               "headline": h, "highlight": _clean(sc.get("highlight"), 40),
                               "duration": min(5.0, max(2.6, d))})
        elif typ == "beat":
            t = _clean(sc.get("text"), 260)
            if t:
                scenes.append({"type": "beat", "text": t, "highlight": _clean(sc.get("highlight"), 40),
                               "duration": min(6.0, max(2.2, d))})
        elif typ == "punchline":
            scenes.append({"type": "punchline", "text": _clean(sc.get("text"), 200),
                           "highlight": _clean(sc.get("highlight"), 40), "duration": min(5.0, max(1.0, d))})
        elif typ == "quote":
            q = _clean(sc.get("quote"), 420)
            if q:
                scenes.append({"type": "quote", "quote": q, "speaker": _clean(sc.get("speaker"), 60),
                               "highlight": _clean(sc.get("highlight"), 40), "duration": min(14.0, max(5.0, d))})
        elif typ == "chart":
            bars = []
            for b in sc.get("bars") or []:
                if isinstance(b, dict) and _clean(b.get("label"), 28):
                    suf = _clean(b.get("suffix"), 8)
                    bars.append({"label": _clean(b.get("label"), 28), "value": _num(b.get("value")),
                                 "prefix": _clean(b.get("prefix"), 2),
                                 "suffix": _SUFFIX_MAP.get(suf.lower(), suf[:3]),
                                 "decimals": int(min(2, max(0, _num(b.get("decimals"), 0))))})
            if bars:
                bars = bars[:MAX_BARS]
                scenes.append({"type": "chart", "mode": "counter" if len(bars) == 1 else "bars",
                               "title": _clean(sc.get("title") or out["title"], 90), "bars": bars,
                               "duration": min(12.0, max(4.0, d))})
        elif typ == "bumper":
            h = _clean(sc.get("headline"), 120)
            if h:
                scenes.append({"type": "bumper", "headline": h, "subtext": _clean(sc.get("subtext"), 140),
                               "highlight": _clean(sc.get("highlight"), 40), "duration": min(6.0, max(3.0, d))})
    allowed = {"story": {"hook", "beat", "punchline"}, "quote": {"quote"}, "chart": {"chart"}, "hook": {"bumper"}}
    scenes = [s for s in scenes if s["type"] in allowed[out["template"]]]
    if out["template"] == "story":
        head = [s for s in scenes if s["type"] == "hook"][:1]
        beats = [s for s in scenes if s["type"] == "beat"][:MAX_BEATS]
        tail = [s for s in scenes if s["type"] == "punchline"][:1]
        for i, b in enumerate(beats):
            b["index"], b["total"] = i + 1, len(beats)
        scenes = head + beats + tail
        tot = sum(x["duration"] for x in scenes)
        if tot > 22.0:
            k = 22.0 / tot
            for x in scenes:
                x["duration"] = round(max(2.2 if x["type"] == "beat" else 2.6, x["duration"] * k), 2)
    else:
        scenes = scenes[:1]
    if not scenes:
        fb = fallback_storyboard(out["title"] or "Motion Studio", out["template"], out["aspect"], out["theme"])
        return fb
    out["scenes"] = scenes
    out["duration"] = round(sum(s["duration"] for s in scenes), 2)
    if not out["title"]:
        s0 = scenes[0]
        out["title"] = s0.get("headline") or s0.get("title") or s0.get("quote") or s0.get("text") or "Motion Studio"
    return out


SYSTEM_PROMPT = """You are a senior motion-graphics director for a finance / crypto / business creator on X and YouTube Shorts.
Turn the user's text into a JSON motion storyboard. Use ONLY facts and words from the user's text; never invent
numbers, names, quotes or events. Keep on-screen text short and punchy (lighten wording for brevity, never change meaning).

Templates:
- story: scenes = one {"type":"hook","kicker":"THE STORY","headline":"<=14 words, curiosity-driving","highlight":"1-3 key words from headline","duration":3.2},
  then 1-6 {"type":"beat","text":"<=28 words","highlight":"key word or number","duration":2.6-5},
  then optionally {"type":"punchline","text":"<=20 words","highlight":"...","duration":3.4}. Chronological order.
- quote: one scene {"type":"quote","speaker":"name or empty","quote":"the quote, verbatim","highlight":"key phrase","duration":6-12}
- chart: one scene {"type":"chart","title":"...","bars":[{"label":"...","value":12.5,"prefix":"$ or empty","suffix":"% or K or M or B or x or empty","decimals":0}],"duration":5-10}. Values must come from the text.
- hook: one scene {"type":"bumper","headline":"<=10 words","subtext":"<=14 words or empty","highlight":"...","duration":3.4}

Also return "title" (short internal title) and "theme": one of obsidian (finance/wealth), terminal (crypto/trading), editorial (minimal).
Return strict JSON: {"template":..., "title":..., "theme":..., "scenes":[...]}"""


def _groq_models():
    env = os.environ.get("GROQ_MODELS", "").strip()
    return tuple(m.strip() for m in env.split(",") if m.strip()) or DEFAULT_GROQ_MODELS


def extract_json(s: str):
    if not s:
        return None
    s = s.strip().replace(FENCE + "json", "").replace(FENCE, "").strip()
    try:
        v = json.loads(s)
        return v if isinstance(v, dict) else None
    except Exception:
        pass
    m = re.search(r"\{.*\}", s, re.S)
    if m:
        try:
            v = json.loads(m.group(0))
            return v if isinstance(v, dict) else None
        except Exception:
            return None
    return None


def call_groq(text: str, template: str, timeout: float = 25.0):
    key = os.environ.get("GROQ_API_KEY", "").strip()
    if not key:
        return None
    body_base = {
        "temperature": 0.4,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": f"Template: {template}\n\nUser text:\n{text[:6000]}"},
        ],
    }
    for model in _groq_models():
        req = urllib.request.Request(GROQ_URL, data=json.dumps(dict(body_base, model=model)).encode(), method="POST",
                                     headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json",
                                              "User-Agent": "motion-studio-bot/1.0"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode())
            parsed = extract_json(data["choices"][0]["message"]["content"])
            if parsed:
                return parsed
        except urllib.error.HTTPError as e:
            print(f"groq {model}: HTTP {e.code}", flush=True)  # never print headers / key
            if e.code in (401, 403):
                return None
        except Exception as e:
            print(f"groq {model}: {type(e).__name__}", flush=True)
        time.sleep(0.3)
    return None


def plan_storyboard(text: str, template=None, aspect: str = "16:9", theme=None, use_llm: bool = True) -> dict:
    template = template if template in TEMPLATES else detect_template(text)
    base = fallback_storyboard(text, template, aspect, theme)
    if not use_llm or not os.environ.get("GROQ_API_KEY", "").strip():
        return base
    llm = call_groq(text, template)
    if not llm:
        return base
    llm = dict(llm)
    llm["template"] = template
    llm["aspect"] = normalize_aspect(aspect) or "16:9"
    if theme:
        llm["theme"] = theme
    llm["source"] = "groq"
    try:
        sb = finalize(llm)
    except Exception:
        return base
    if sb.get("source") != "groq":
        return base
    return sb
