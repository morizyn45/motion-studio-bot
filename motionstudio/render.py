"""Frame-accurate HTML5 Canvas renderer in headless Chromium (Playwright) -> FFmpeg H.264 (yuv420p) + AAC."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from .audio import build_soundtrack, silent_track
from .storyboard import ASPECTS, finalize, normalize_aspect, normalize_theme

ROOT = Path(__file__).resolve().parent.parent
ASSETS = Path(__file__).resolve().parent / "assets"
FONTS = ROOT / "fonts"
FPS = 30


def find_ffmpeg() -> str:
    return os.environ.get("FFMPEG") or shutil.which("ffmpeg") or "ffmpeg"


def find_chrome() -> str | None:
    for c in (os.environ.get("CHROME_PATH"), "/usr/bin/google-chrome", "/usr/bin/google-chrome-stable",
              "/usr/bin/chromium", "/usr/bin/chromium-browser", "/opt/google/chrome/chrome"):
        if c and Path(c).exists():
            return c
    return None


def _worker(args) -> None:
    """Render a contiguous range of frames in its own Chromium (runs in a separate process)."""
    sb, stage_uri, frames_dir, idxs, fps = args
    from playwright.sync_api import sync_playwright

    w, h = ASPECTS[sb["aspect"]]
    chrome = find_chrome()
    with sync_playwright() as p:
        launch = {"args": ["--no-sandbox", "--disable-gpu", "--disable-dev-shm-usage", "--font-render-hinting=none",
                           "--force-color-profile=srgb", "--hide-scrollbars"]}
        if chrome:
            launch["executable_path"] = chrome
        browser = p.chromium.launch(**launch)
        page = browser.new_page(viewport={"width": w, "height": h}, device_scale_factor=1)
        page.goto(stage_uri)
        page.evaluate("async (sb) => { await window.init(sb, %d, %d); }" % (w, h), sb)
        for i in idxs:
            page.evaluate("t => window.renderAt(t)", i / fps)
            page.screenshot(path=str(Path(frames_dir) / ("f%05d.jpg" % i)), type="jpeg", quality=95)
        browser.close()


def default_workers() -> int:
    cpu = os.cpu_count() or 2
    return max(1, min(6, cpu))


def render_frames(sb: dict, frames_dir: Path, fps: int = FPS, workers: int | None = None) -> tuple:
    """Render every frame as JPEG with several Chromium processes in parallel. Each frame is drawn deterministically
    from its timestamp (window.renderAt), so output does not depend on timing or on how frames are split."""
    import multiprocessing as mp

    total = float(sb["duration"])
    n_frames = int(round(total * fps))
    workers = workers or int(os.environ.get("RENDER_WORKERS") or default_workers())
    workers = max(1, min(workers, n_frames))
    html = (ASSETS / "stage.html").read_text(encoding="utf-8").replace("FONTDIR", FONTS.as_uri())
    stage = frames_dir.parent / "stage.html"
    stage.write_text(html, encoding="utf-8")
    chunk = (n_frames + workers - 1) // workers
    jobs = []
    for k in range(workers):
        idxs = list(range(k * chunk, min(n_frames, (k + 1) * chunk)))
        if idxs:
            jobs.append((sb, stage.as_uri(), str(frames_dir), idxs, fps))
    if len(jobs) == 1:
        _worker(jobs[0])
    else:
        ctx = mp.get_context("fork")
        with ctx.Pool(len(jobs)) as pool:
            pool.map(_worker, jobs)
    missing = [i for i in range(n_frames) if not (frames_dir / ("f%05d.jpg" % i)).exists()]
    if missing:
        raise RuntimeError("missing frames: %s" % missing[:5])
    return n_frames, total


def render_video(sb: dict, out_path, audio: bool = True, fps: int = FPS) -> dict:
    sb = dict(sb)
    sb["aspect"] = normalize_aspect(sb.get("aspect")) or "16:9"
    sb["theme"] = normalize_theme(sb.get("theme")) or "obsidian"
    sb = finalize(sb)
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    tmp = Path(tempfile.mkdtemp(prefix="motionstudio_"))
    frames = tmp / "frames"
    frames.mkdir()
    try:
        n_frames, total = render_frames(sb, frames, fps)
        t_frames = time.time() - t0
        wav = tmp / "audio.wav"
        if audio:
            build_soundtrack(sb, wav)
        else:
            silent_track(total, wav)
        w, h = ASPECTS[sb["aspect"]]
        cmd = [find_ffmpeg(), "-y", "-hide_banner", "-loglevel", "error",
               "-framerate", str(fps), "-i", str(frames / "f%05d.jpg"), "-i", str(wav),
               "-map", "0:v", "-map", "1:a",
               "-c:v", "libx264", "-preset", os.environ.get("X264_PRESET", "veryfast"), "-crf", "19",
               "-pix_fmt", "yuv420p", "-color_range", "tv", "-r", str(fps), "-profile:v", "high",
               "-vf", "scale=%d:%d:flags=lanczos,format=yuv420p,scale=out_range=tv" % (w, h),
               "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-shortest", "-movflags", "+faststart", str(out_path)]
        subprocess.run(cmd, check=True)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return {"path": str(out_path), "frames": n_frames, "duration": total, "width": w, "height": h,
            "render_frames_s": round(t_frames, 2), "elapsed_s": round(time.time() - t0, 2),
            "bytes": out_path.stat().st_size}


def probe(path) -> dict:
    ffprobe = shutil.which("ffprobe") or "ffprobe"
    out = subprocess.run([ffprobe, "-v", "error", "-show_entries",
                          "stream=codec_type,codec_name,width,height,r_frame_rate,pix_fmt:format=duration,size",
                          "-of", "json", str(path)], capture_output=True, text=True, check=True).stdout
    return json.loads(out)
