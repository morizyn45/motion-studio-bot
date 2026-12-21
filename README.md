# Motion Studio Telegram Bot

Turn any text, X story, quote or finance stats into sleek motion-graphics videos (16:9 for X, 9:16 for Shorts/TikTok),
straight from Telegram. Runs **free for life** on GitHub Actions Ubuntu CPU runners: no paid APIs, no GPU.

Inspired by the CPU motion stack of [ai-motion-studio](https://github.com/gmidave/ai-motion-studio) (HyperFrames / Remotion
style HTML compositions + FFmpeg). Motion Studio uses its own lightweight engine: a frame-accurate HTML5 Canvas
composition rendered in headless Chromium (Playwright) by several parallel processes, encoded by FFmpeg to H.264
(yuv420p, 30 fps) + AAC. A 22 s 1080p video renders in about 15-20 s on an 8-core CPU.

- **Storyboards:** Groq free tier (openai/gpt-oss-120b, qwen/qwen3.8-27b, openai/gpt-oss-20b) turns text into a JSON
  MotionStoryboard. Without GROQ_API_KEY (or if Groq fails) a deterministic planner is used. Only the user's own words
  and numbers are put on screen.
- **Audio:** procedural whooshes, sub-drops and a soft drone generated with numpy (no samples, no copyright). /sound off mutes.
- **Templates:** Viral Story Breakdown, Editorial Quote Card, Animated Finance Chart / Stat, 3-Second Hook Bumper.
- **Themes:** Obsidian Gold, Terminal Green, Clean Editorial.

## Use it in Telegram
- Paste any text: the bot picks Story (or Chart for a "Title | A: 1, B: 2" spec, or Quote for a quoted line).
- /story <text>
- /quote <speaker> | <quote>
- /chart <title> | <label:value, label:value>
- /hook <headline> | <subtext>
- /style, /format, /sound, /settings, /help

Every video comes with buttons to switch 16:9 / 9:16, style, template and sound and re-render.

## Owner lock
Set CLAIM_CODE (then send /claim <code> once) or ALLOWED_CHAT_IDS. If neither is set, the first chat that sends /start
becomes the owner. Everyone else is refused.

## Secrets (Settings -> Secrets and variables -> Actions)
- TELEGRAM_BOT_TOKEN (required)
- GROQ_API_KEY (optional, smarter storyboards)
- CLAIM_CODE, ALLOWED_CHAT_IDS, STORE_KEY (optional)

## CLI
    python -m motionstudio render --template story --aspect 16:9 --theme obsidian --text "..." -o out.mp4
    python -m unittest discover -s tests -v

Fonts: Inter, Space Grotesk, Instrument Serif, JetBrains Mono (SIL Open Font License).
