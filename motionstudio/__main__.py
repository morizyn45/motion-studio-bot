"""CLI:  python -m motionstudio render --template story --aspect 16:9 --theme obsidian --text "..." -o out.mp4
        python -m motionstudio bot            (run locally with TELEGRAM_BOT_TOKEN set)"""
from __future__ import annotations

import argparse
import json
import sys


def main(argv=None):
    ap = argparse.ArgumentParser(prog="motionstudio")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("render")
    r.add_argument("--text", required=True)
    r.add_argument("--template", default=None, choices=["story", "quote", "chart", "hook"])
    r.add_argument("--aspect", default="16:9")
    r.add_argument("--theme", default=None)
    r.add_argument("--mute", action="store_true")
    r.add_argument("--llm", action="store_true", help="use Groq if GROQ_API_KEY is set")
    r.add_argument("-o", "--output", default="out.mp4")
    r.add_argument("--save-storyboard", default=None)
    sub.add_parser("bot")
    a = ap.parse_args(argv)
    if a.cmd == "render":
        from .render import render_video
        from .storyboard import plan_storyboard
        sb = plan_storyboard(a.text, a.template, a.aspect, a.theme, use_llm=a.llm)
        if a.save_storyboard:
            with open(a.save_storyboard, "w") as f:
                json.dump(sb, f, indent=1, ensure_ascii=False)
        info = render_video(sb, a.output, audio=not a.mute)
        print(json.dumps({"storyboard": sb, "render": info}, indent=1, ensure_ascii=False))
    elif a.cmd == "bot":
        from .bot import poll
        poll()


if __name__ == "__main__":
    sys.exit(main())
