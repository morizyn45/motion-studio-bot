"""Procedural, royalty-free soundtrack: soft whooshes on scene changes, a sub-drop on the hook / reveals and a very
subtle low drone bed. Generated with numpy only ($0, no samples, no copyright issues)."""
from __future__ import annotations

import wave
from pathlib import Path

import numpy as np

SR = 48000


def whoosh(dur=0.7, rng=None):
    rng = rng or np.random.default_rng(1)
    n = int(dur * SR)
    noise = rng.standard_normal(n)
    t = np.linspace(0, 1, n)
    cutoff = 0.02 + 0.35 * np.sin(np.pi * t) ** 2
    out = np.zeros(n)
    y = 0.0
    for i in range(n):
        y += cutoff[i] * (noise[i] - y)
        out[i] = y
    out *= np.sin(np.pi * t) ** 2
    return out / (np.max(np.abs(out)) + 1e-9)


def sub_drop(dur=1.3, f0=95.0, f1=36.0):
    n = int(dur * SR)
    t = np.arange(n) / SR
    f = f1 + (f0 - f1) * np.exp(-t / 0.25)
    phase = 2 * np.pi * np.cumsum(f) / SR
    sig = np.sin(phase) + 0.25 * np.sin(2 * phase)
    a = np.clip(t / 0.008, 0, 1) * np.exp(-np.clip(t - 0.008, 0, None) / 0.45)
    sig *= a
    return sig / (np.max(np.abs(sig)) + 1e-9)


def tick(dur=0.08, f=1800.0):
    n = int(dur * SR)
    t = np.arange(n) / SR
    return np.sin(2 * np.pi * f * t) * np.exp(-t / 0.018)


def drone(dur):
    n = int(dur * SR)
    t = np.arange(n) / SR
    sig = 0.6 * np.sin(2 * np.pi * 55 * t) + 0.3 * np.sin(2 * np.pi * 55.4 * t) + 0.15 * np.sin(2 * np.pi * 110.2 * t)
    fade = np.clip(t / 1.0, 0, 1) * np.clip((dur - t) / 1.0, 0, 1)
    return sig * fade


def scene_starts(sb: dict) -> list:
    starts, acc = [], 0.0
    for s in sb["scenes"]:
        starts.append(acc)
        acc += s["duration"]
    return starts


def build_soundtrack(sb: dict, path) -> Path:
    total = float(sb["duration"]) + 0.3
    n = int(total * SR)
    left = np.zeros(n)
    right = np.zeros(n)
    rng = np.random.default_rng(7)

    def add(sig, at, gain, pan=0.0):
        i = int(max(0.0, at) * SR)
        j = min(n, i + len(sig))
        if j <= i:
            return
        s = sig[: j - i] * gain
        left[i:j] += s * (1 - max(0.0, pan))
        right[i:j] += s * (1 + min(0.0, pan))

    add(drone(total), 0, 0.035)
    starts = scene_starts(sb)
    w = whoosh(rng=rng)
    sub = sub_drop()
    for k, st in enumerate(starts):
        typ = sb["scenes"][k]["type"]
        if k > 0:
            add(w, st - 0.35, 0.16, pan=-0.3 if k % 2 else 0.3)
        if k == 0 or typ in ("punchline", "chart", "quote"):
            add(sub, st + (0.05 if k == 0 else 0.0), 0.42 if k == 0 else 0.32)
        if typ == "chart":
            for b in range(len(sb["scenes"][k].get("bars", []))):
                add(tick(f=1500 + 120 * b), st + 0.55 + 0.18 * b, 0.05)
    peak = max(np.max(np.abs(left)), np.max(np.abs(right)), 1e-9)
    pcm = np.stack([left, right], axis=1) * min(1.0, 0.89 / peak)
    path = Path(path)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(SR)
        wf.writeframes((pcm * 32767).astype(np.int16).tobytes())
    return path


def silent_track(duration: float, path) -> Path:
    n = int((duration + 0.3) * SR)
    path = Path(path)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(SR)
        wf.writeframes(np.zeros((n, 2), dtype=np.int16).tobytes())
    return path
