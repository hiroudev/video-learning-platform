"""Helpers shared by the video tools: narration (AivisSpeech), title slides, the browser, a throwaway server.

Nothing here holds machine specific paths: outputs go to <repo>/build/videos, the font comes from the
app's own static folder, and the speech engine address is a command line option.
"""
from __future__ import annotations

import contextlib
import hashlib
import html
import io
import json
import os
import secrets
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import wave
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
BUILD = REPO / "build" / "videos"
CACHE = BUILD / "audio-cache"
FONT_CSS = REPO / "app" / "static" / "fonts" / "noto-sans-jp" / "font.css"
FPS, W, H = 30, 1920, 1080
# AivisSpeech speaker of the narration; any installed voice works (see GET /speakers of the engine)
SPEAKER = int(os.environ.get("VLP_TTS_SPEAKER", "1310138976"))
LEAD, PAUSE, TAIL = 0.5, 0.35, 0.8
READING = {"AI": "エーアイ", "ID": "アイディー", "Excel": "エクセル", "PowerPoint": "パワーポイント",
           "HTML": "エイチティーエムエル"}


# ---- narration ----------------------------------------------------------------------------------
def reading(text: str) -> str:
    for k in sorted(READING, key=len, reverse=True):
        text = text.replace(k, READING[k])
    return text


def tts(base: str, text: str) -> bytes:
    """WAV bytes for one sentence; kept in build/videos/audio-cache so re-renders need no engine."""
    key = hashlib.sha256(f"{SPEAKER}|{text}".encode()).hexdigest()[:16]
    path = CACHE / f"{key}.wav"
    if path.exists():
        return path.read_bytes()
    q = urllib.parse.urlencode({"text": text, "speaker": SPEAKER})
    try:
        with urllib.request.urlopen(urllib.request.Request(f"{base}/audio_query?{q}", method="POST"), timeout=120) as r:
            query = json.load(r)
    except OSError as exc:
        raise SystemExit(f"speech engine not reachable at {base} ({exc}); start AivisSpeech or pass --tts") from exc
    req = urllib.request.Request(f"{base}/synthesis?speaker={SPEAKER}", data=json.dumps(query).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=300) as r:
        data = r.read()
    CACHE.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return data


def read_wav(data: bytes):
    with wave.open(io.BytesIO(data)) as w:
        assert w.getsampwidth() == 2, "16-bit PCM expected"
        return w.getframerate(), w.getnchannels(), w.readframes(w.getnframes())


def font_css() -> str:
    return FONT_CSS.read_text(encoding="utf-8").replace("url(./", f"url({FONT_CSS.parent.as_uri()}/")


# ---- title slides (dark cards at the start and end of a video) ----------------------------------
TITLE_CSS = """
* { box-sizing: border-box; margin: 0; padding: 0; }
html, body { width: 1920px; height: 1080px; overflow: hidden; }
body { word-break: auto-phrase; font-family: "Noto Sans JP Variable", sans-serif; color: #fff; position: relative;
  background: radial-gradient(1200px 700px at 80% 20%, #134e4a 0%, #0b2e2b 55%, #071f1d 100%); }
.title-wrap { position: absolute; left: 160px; right: 160px; top: 50%; transform: translateY(-50%); }
.kicker { font-size: 32px; letter-spacing: .2em; color: #99f6e4; margin-bottom: 36px; font-weight: 600; }
h1 { font-size: 112px; font-weight: 800; line-height: 1.25; letter-spacing: .02em; }
h1.closing { font-size: 96px; }
.hl { color: #fcd34d; }
.lead { font-size: 44px; margin-top: 44px; color: #ccfbf1; font-weight: 500; }
.foot { position: absolute; right: 140px; bottom: 56px; font-size: 22px; color: #5eead4; letter-spacing: .05em; }
"""


def title_html(body: str, foot: str, css: str) -> str:
    return (f"<!doctype html><html lang='ja'><head><meta charset='utf-8'><style>{css}{TITLE_CSS}</style></head>"
            f"<body>{body}<div class='foot'>{html.escape(foot)}</div></body></html>")


# ---- browser -------------------------------------------------------------------------------------
def launch(p):
    """Installed Chrome when there is one, else Playwright's own Chromium (`playwright install chromium`)."""
    try:
        return p.chromium.launch(channel="chrome")
    except Exception:
        return p.chromium.launch()


def ffmpeg() -> str:
    import imageio_ffmpeg

    return imageio_ffmpeg.get_ffmpeg_exe()


# ---- throwaway server -----------------------------------------------------------------------------
def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def app_env(data: Path) -> dict:
    """Environment for running the app on a throwaway data folder: no .env, random secrets."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("VLP_")}
    env.update({
        "VLP_ENV_FILE": str(data / "no.env"),       # never read the real .env
        "VLP_DATA_DIR": str(data),
        "VLP_SECRET_KEY": secrets.token_hex(32),
        "VLP_ADMIN_PASSWORD": secrets.token_hex(16),
        "VLP_ADMIN_ALLOWED_NETWORKS": "127.0.0.1/32",
    })
    return env


def run_app(data: Path, *args: str) -> None:
    subprocess.run([sys.executable, "-m", "app", *args], cwd=REPO, env=app_env(data), check=True)


@contextlib.contextmanager
def server(data: Path):
    """Serve the app on `data` at a free local port for the duration of the block; yields the base URL."""
    port = free_port()
    log = open(data / "server.log", "w")
    proc = subprocess.Popen([sys.executable, "-m", "app", "serve", "--host", "127.0.0.1", "--port", str(port)],
                            cwd=REPO, env=app_env(data), stdout=log, stderr=subprocess.STDOUT)
    base = f"http://127.0.0.1:{port}"
    try:
        for _ in range(100):
            if proc.poll() is not None:
                raise SystemExit(f"server stopped; see {data / 'server.log'}")
            try:
                urllib.request.urlopen(base + "/", timeout=1)
                break
            except urllib.error.HTTPError:
                break                               # it answers
            except OSError:
                time.sleep(0.2)
        else:
            raise SystemExit("server did not start")
        yield base
    finally:
        proc.terminate()
        try:
            proc.wait(10)
        except subprocess.TimeoutExpired:
            proc.kill()
        log.close()
